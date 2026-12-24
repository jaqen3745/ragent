/*
 * Licensed to the Apache Software Foundation (ASF) under one or more
 * contributor license agreements.  See the NOTICE file distributed with
 * this work for additional information regarding copyright ownership.
 * The ASF licenses this file to You under the Apache License, Version 2.0
 * (the "License"); you may not use this file except in compliance with
 * the License.  You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

package com.nageoffer.ai.ragent.ingestion.service.impl;

import cn.hutool.core.collection.CollUtil;
import cn.hutool.core.bean.BeanUtil;
import cn.hutool.core.lang.Assert;
import cn.hutool.core.util.StrUtil;
import com.baomidou.mybatisplus.core.conditions.query.LambdaQueryWrapper;
import com.google.gson.Gson;
import com.mzt.logapi.starter.annotation.LogRecord;
import com.nageoffer.ai.ragent.audit.constant.BizChangeBizType;
import com.nageoffer.ai.ragent.audit.constant.BizChangeOperationType;
import com.nageoffer.ai.ragent.audit.support.BizChangeLogContext;
import com.nageoffer.ai.ragent.knowledge.dao.entity.KnowledgeBaseDO;
import com.nageoffer.ai.ragent.rag.controller.request.IntentNodeCreateRequest;
import com.nageoffer.ai.ragent.rag.controller.request.IntentNodeUpdateRequest;
import com.nageoffer.ai.ragent.rag.controller.vo.IntentNodeTreeVO;
import com.nageoffer.ai.ragent.rag.dao.entity.IntentNodeDO;
import com.nageoffer.ai.ragent.rag.dao.mapper.IntentNodeMapper;
import com.nageoffer.ai.ragent.knowledge.dao.mapper.KnowledgeBaseMapper;
import com.nageoffer.ai.ragent.rag.enums.IntentKind;
import com.nageoffer.ai.ragent.rag.enums.IntentLevel;
import com.nageoffer.ai.ragent.framework.context.UserContext;
import com.nageoffer.ai.ragent.framework.exception.ClientException;
import com.nageoffer.ai.ragent.framework.exception.ServiceException;
import com.nageoffer.ai.ragent.ingestion.service.IntentTreeService;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Deque;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.Predicate;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class IntentTreeServiceImpl implements IntentTreeService {

    private final IntentNodeMapper intentNodeMapper;
    private final KnowledgeBaseMapper knowledgeBaseMapper;
    private final BizChangeLogContext bizChangeLogContext;

    private static final Gson GSON = new Gson();

    @Override
    public List<IntentNodeTreeVO> getFullTree() {
        List<IntentNodeDO> list = intentNodeMapper.selectList(new LambdaQueryWrapper<IntentNodeDO>()
                .eq(IntentNodeDO::getDeleted, 0)
                .orderByAsc(IntentNodeDO::getSortOrder, IntentNodeDO::getId));

        Map<String, List<IntentNodeDO>> childrenMap = buildChildrenMap(list);
        Set<String> codes = list.stream().map(IntentNodeDO::getIntentCode).collect(Collectors.toSet());

        // 父节点没了的也当顶层显示，它们问答时还在生效，藏起来就没人能处理
        List<IntentNodeDO> roots = new ArrayList<>(list.stream().filter(node -> !codes.contains(node.getParentCode())).toList());
        // 剩下没走到的是互为父子、绕成圈的，从圈里排在最前的开始显示
        roots.addAll(list);

        Set<String> shown = new HashSet<>();
        return roots.stream()
                .filter(root -> shown.add(root.getIntentCode()))
                .map(root -> buildTree(root, childrenMap, shown))
                .toList();
    }

    /**
     * @param shown 已经放进树里的节点，绕成圈时靠它停下来
     */
    private IntentNodeTreeVO buildTree(IntentNodeDO current, Map<String, List<IntentNodeDO>> childrenMap, Set<String> shown) {
        IntentNodeTreeVO result = BeanUtil.toBean(current, IntentNodeTreeVO.class);
        result.setCollectionNames(effectiveCollectionNames(current));
        List<IntentNodeTreeVO> children = childrenMap.getOrDefault(current.getIntentCode(), List.of()).stream()
                .filter(child -> shown.add(child.getIntentCode()))
                .map(child -> buildTree(child, childrenMap, shown))
                .toList();
        if (!children.isEmpty()) {
            result.setChildren(children);
        }
        return result;
    }

    @Override
    @LogRecord(
            success = "创建意图节点：{{#requestParam.name}}",
            fail = "创建意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.CREATE,
            bizNo = BizChangeLogContext.BIZ_ID_EXPRESSION,
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public String createNode(IntentNodeCreateRequest requestParam) {
        // 简单重复校验：intentCode 不允许重复
        long count = intentNodeMapper.selectCount(new LambdaQueryWrapper<IntentNodeDO>()
                .eq(IntentNodeDO::getIntentCode, requestParam.getIntentCode())
                .eq(IntentNodeDO::getDeleted, 0));
        if (count > 0) {
            throw new ClientException("意图标识已存在: " + requestParam.getIntentCode());
        }
        String parentCode = StrUtil.blankToDefault(requestParam.getParentCode(), null);
        requireValidParent(parentCode, requestParam.getIntentCode());

        int kind = requestParam.getKind() == null ? IntentKind.KB.getCode() : requestParam.getKind();
        if (Objects.equals(kind, IntentKind.MCP.getCode())) {
            requireUniqueMcpToolId(StrUtil.trim(requestParam.getMcpToolId()), null);
        }
        CollectionBinding collectionBinding = Objects.equals(kind, IntentKind.KB.getCode())
                ? resolveCreateCollectionBinding(requestParam)
                : CollectionBinding.empty();
        if (Objects.equals(requestParam.getLevel(), IntentLevel.TOPIC.getCode())
                && Objects.equals(kind, IntentKind.KB.getCode())
                && collectionBinding.collectionNames().isEmpty()) {
            throw new ClientException("TOPIC级别的RAG检索节点必须至少指定一个目标知识库");
        }

        IntentNodeDO node = IntentNodeDO.builder()
                .intentCode(requestParam.getIntentCode())
                .kbId(collectionBinding.primaryKbId())
                .collectionName(firstOrNull(collectionBinding.collectionNames()))
                .collectionNames(collectionBinding.collectionNames())
                .name(requestParam.getName())
                .level(requestParam.getLevel())
                .parentCode(parentCode)
                .description(requestParam.getDescription())
                .mcpToolId(Objects.equals(kind, IntentKind.MCP.getCode())
                        ? StrUtil.trim(requestParam.getMcpToolId()) : null)
                .requireConfirm(normalizeRequireConfirm(requestParam.getRequireConfirm(), kind))
                .examples(
                        requestParam.getExamples() == null ? null : GSON.toJson(requestParam.getExamples())
                )
                .topK(normalizeTopK(requestParam.getTopK()))
                .kind(kind)
                .sortOrder(
                        requestParam.getSortOrder() == null ? 0 : requestParam.getSortOrder()
                )
                .enabled(
                        requestParam.getEnabled() == null ? 1 : requestParam.getEnabled()
                )
                .createBy(UserContext.getUsername())
                .updateBy(UserContext.getUsername())
                .promptSnippet(Objects.equals(kind, IntentKind.MCP.getCode()) ? null : requestParam.getPromptSnippet())
                .promptTemplate(Objects.equals(kind, IntentKind.MCP.getCode()) ? null : requestParam.getPromptTemplate())
                .deleted(0)
                .build();

        intentNodeMapper.insert(node);

        bizChangeLogContext.put(String.valueOf(node.getId()), null, node);
        return String.valueOf(node.getId());
    }

    @Override
    @LogRecord(
            success = "更新意图节点：{{#id}}",
            fail = "更新意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.UPDATE,
            bizNo = "{{#id}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void updateNode(String id, IntentNodeUpdateRequest req) {
        IntentNodeDO node = intentNodeMapper.selectById(id);
        if (node == null || Objects.equals(node.getDeleted(), 1)) {
            throw new ServiceException("节点不存在或已删除: id=" + id);
        }
        IntentNodeDO before = BeanUtil.copyProperties(node, IntentNodeDO.class);

        if (req.getName() != null) {
            node.setName(req.getName());
        }
        if (req.getLevel() != null) {
            node.setLevel(req.getLevel());
        }
        // 不传是不改，传空字符串是放到顶层
        if (req.getParentCode() != null) {
            String parentCode = StrUtil.blankToDefault(req.getParentCode(), null);
            if (!Objects.equals(parentCode, node.getParentCode())) {
                requireValidParent(parentCode, node.getIntentCode());
                node.setParentCode(parentCode);
            }
        }
        if (req.getDescription() != null) {
            node.setDescription(req.getDescription());
        }
        if (req.getExamples() != null) {
            node.setExamples(GSON.toJson(req.getExamples()));
        }
        if (req.getMcpToolId() != null) {
            node.setMcpToolId(StrUtil.trim(req.getMcpToolId()));
        }

        CollectionBinding collectionBinding = null;
        if (req.getCollectionNames() != null) {
            collectionBinding = resolveCollectionBinding(req.getCollectionNames());
        } else if (req.getCollectionName() != null) {
            collectionBinding = resolveCollectionBinding(
                    StrUtil.isBlank(req.getCollectionName()) ? List.of() : List.of(req.getCollectionName())
            );
        }
        if (collectionBinding != null) {
            applyCollectionBinding(node, collectionBinding);
        }
        if (req.getTopK() != null) {
            node.setTopK(normalizeTopK(req.getTopK()));
        }
        if (req.getKind() != null) {
            node.setKind(req.getKind());
        }
        if (req.getRequireConfirm() != null) {
            node.setRequireConfirm(normalizeRequireConfirm(req.getRequireConfirm(), node.getKind()));
        }
        if (Objects.equals(node.getKind(), IntentKind.MCP.getCode())) {
            requireUniqueMcpToolId(node.getMcpToolId(), id);
        } else {
            node.setMcpToolId(null);
            node.setRequireConfirm(0);
        }
        if (!Objects.equals(node.getKind(), IntentKind.KB.getCode())) {
            applyCollectionBinding(node, CollectionBinding.empty());
        }
        if (Objects.equals(node.getKind(), IntentKind.KB.getCode())
                && Objects.equals(node.getLevel(), IntentLevel.TOPIC.getCode())
                && effectiveCollectionNames(node).isEmpty()) {
            throw new ClientException("TOPIC级别的RAG检索节点必须至少指定一个目标知识库");
        }
        if (req.getSortOrder() != null) {
            node.setSortOrder(req.getSortOrder());
        }
        if (req.getEnabled() != null) {
            if (Objects.equals(req.getEnabled(), 0) && !Objects.equals(node.getEnabled(), 0)) {
                requireNoEnabledDescendants("停用失败", List.of(node));
            }
            node.setEnabled(req.getEnabled());
        }
        if (!Objects.equals(node.getKind(), IntentKind.MCP.getCode())) {
            if (req.getPromptSnippet() != null) {
                node.setPromptSnippet(req.getPromptSnippet());
            }
            if (req.getPromptTemplate() != null) {
                node.setPromptTemplate(req.getPromptTemplate());
            }
        }
        node.setUpdateBy(UserContext.getUsername());
        intentNodeMapper.updateById(node);

        bizChangeLogContext.put(id, before, intentNodeMapper.selectById(id));
    }

    @Override
    @LogRecord(
            success = "删除意图节点：{{#id}}",
            fail = "删除意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.DELETE,
            bizNo = "{{#id}}",
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void deleteNode(String id) {
        IntentNodeDO node = intentNodeMapper.selectById(id);
        if (node == null || Objects.equals(node.getDeleted(), 1)) {
            throw new ServiceException("节点不存在或已删除: id=" + id);
        }
        requireNoOtherDescendants("删除失败", List.of(node));
        IntentNodeDO before = BeanUtil.copyProperties(node, IntentNodeDO.class);
        intentNodeMapper.deleteById(id);

        bizChangeLogContext.put(id, before, null);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    @LogRecord(
            success = "批量启用意图节点",
            fail = "批量启用意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.ENABLE,
            bizNo = BizChangeLogContext.BIZ_ID_EXPRESSION,
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void batchEnableNodes(List<String> ids) {
        List<IntentNodeDO> targetNodes = listAndValidateTargetNodes(ids);
        List<IntentNodeDO> before = copyNodes(targetNodes);
        String operator = UserContext.getUsername();
        targetNodes.forEach(node -> {
            node.setEnabled(1);
            node.setUpdateBy(operator);
        });
        intentNodeMapper.updateById(targetNodes);
        bizChangeLogContext.put("BATCH", before, targetNodes);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    @LogRecord(
            success = "批量禁用意图节点",
            fail = "批量禁用意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.DISABLE,
            bizNo = BizChangeLogContext.BIZ_ID_EXPRESSION,
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void batchDisableNodes(List<String> ids) {
        List<IntentNodeDO> targetNodes = listAndValidateTargetNodes(ids);
        List<IntentNodeDO> before = copyNodes(targetNodes);
        requireNoEnabledDescendants("批量停用失败", targetNodes);
        String operator = UserContext.getUsername();
        targetNodes.forEach(node -> {
            node.setEnabled(0);
            node.setUpdateBy(operator);
        });
        intentNodeMapper.updateById(targetNodes);
        bizChangeLogContext.put("BATCH", before, targetNodes);
    }

    @Override
    @Transactional(rollbackFor = Exception.class)
    @LogRecord(
            success = "批量删除意图节点",
            fail = "批量删除意图节点失败：{{#_errorMsg}}",
            type = BizChangeBizType.INTENT_TREE,
            subType = BizChangeOperationType.DELETE,
            bizNo = BizChangeLogContext.BIZ_ID_EXPRESSION,
            extra = BizChangeLogContext.SNAPSHOT_EXPRESSION,
            condition = BizChangeLogContext.RECORD_CONDITION
    )
    public void batchDeleteNodes(List<String> ids) {
        List<IntentNodeDO> targetNodes = listAndValidateTargetNodes(ids);
        List<IntentNodeDO> before = copyNodes(targetNodes);
        requireNoOtherDescendants("批量删除失败", targetNodes);
        intentNodeMapper.deleteByIds(targetNodes.stream().map(IntentNodeDO::getId).toList());
        bizChangeLogContext.put("BATCH", before, null);
    }

    /**
     * 规范化节点级 TopK：
     * - null 表示未配置，回退全局默认
     * - 仅允许正整数
     */
    private Integer normalizeTopK(Integer topK) {
        if (topK == null) {
            return null;
        }
        if (topK <= 0) {
            throw new ClientException("节点级 TopK 必须大于 0");
        }
        return topK;
    }

    /**
     * 一个 MCP 工具只允许一个节点：Agent 按工具名装配，节点上的确认开关就是该工具的开关，不做多节点合并
     *
     * @param excludeId 更新时排除自身
     */
    private void requireUniqueMcpToolId(String toolId, String excludeId) {
        if (StrUtil.isBlank(toolId)) {
            return;
        }
        long count = intentNodeMapper.selectCount(new LambdaQueryWrapper<IntentNodeDO>()
                .eq(IntentNodeDO::getKind, IntentKind.MCP.getCode())
                .eq(IntentNodeDO::getMcpToolId, toolId)
                .eq(IntentNodeDO::getDeleted, 0)
                .ne(excludeId != null, IntentNodeDO::getId, excludeId));
        if (count > 0) {
            throw new ClientException("MCP 工具已被其他节点关联，一个工具只允许配置一个节点: " + toolId);
        }
    }

    private Integer normalizeRequireConfirm(Integer requireConfirm, Integer kind) {
        if (!Objects.equals(kind, IntentKind.MCP.getCode())) {
            return 0;
        }
        return Objects.equals(requireConfirm, 1) ? 1 : 0;
    }

    /**
     * 创建接口兼容旧的 kbId，同时将新的 collectionNames 作为明确的优先输入
     */
    private CollectionBinding resolveCreateCollectionBinding(IntentNodeCreateRequest request) {
        if (request.getCollectionNames() != null) {
            return resolveCollectionBinding(request.getCollectionNames());
        }
        if (StrUtil.isBlank(request.getKbId())) {
            return CollectionBinding.empty();
        }
        KnowledgeBaseDO knowledgeBase = knowledgeBaseMapper.selectById(request.getKbId());
        if (knowledgeBase == null || Objects.equals(knowledgeBase.getDeleted(), 1)) {
            throw new ClientException("知识库不存在或已删除: " + request.getKbId());
        }
        return new CollectionBinding(List.of(knowledgeBase.getCollectionName()), knowledgeBase.getId());
    }

    /**
     * 校验 Collection 均来自有效知识库，并保持前端选择顺序
     */
    private CollectionBinding resolveCollectionBinding(List<String> requestedCollectionNames) {
        List<String> collectionNames = normalizeCollectionNames(requestedCollectionNames);
        if (collectionNames.isEmpty()) {
            return CollectionBinding.empty();
        }

        List<KnowledgeBaseDO> knowledgeBases = knowledgeBaseMapper.selectList(
                new LambdaQueryWrapper<KnowledgeBaseDO>()
                        .in(KnowledgeBaseDO::getCollectionName, collectionNames)
                        .eq(KnowledgeBaseDO::getDeleted, 0)
        );
        Map<String, KnowledgeBaseDO> byCollectionName = knowledgeBases.stream()
                .collect(Collectors.toMap(KnowledgeBaseDO::getCollectionName, item -> item));
        List<String> missing = collectionNames.stream()
                .filter(collectionName -> !byCollectionName.containsKey(collectionName))
                .toList();
        if (!missing.isEmpty()) {
            throw new ClientException("知识库 Collection 不存在或已删除: " + missing);
        }

        return new CollectionBinding(
                collectionNames,
                byCollectionName.get(collectionNames.get(0)).getId()
        );
    }

    private List<String> normalizeCollectionNames(List<String> collectionNames) {
        if (collectionNames == null) {
            return List.of();
        }
        LinkedHashSet<String> normalized = collectionNames.stream()
                .filter(Objects::nonNull)
                .map(String::trim)
                .filter(StrUtil::isNotBlank)
                .collect(Collectors.toCollection(LinkedHashSet::new));
        return List.copyOf(normalized);
    }

    private void applyCollectionBinding(IntentNodeDO node, CollectionBinding binding) {
        node.setCollectionNames(binding.collectionNames());
        node.setCollectionName(firstOrNull(binding.collectionNames()));
        node.setKbId(binding.primaryKbId());
    }

    private List<String> effectiveCollectionNames(IntentNodeDO node) {
        if (CollUtil.isNotEmpty(node.getCollectionNames())) {
            return normalizeCollectionNames(node.getCollectionNames());
        }
        if (StrUtil.isNotBlank(node.getCollectionName())) {
            return List.of(node.getCollectionName().trim());
        }
        return List.of();
    }

    private String firstOrNull(List<String> values) {
        return CollUtil.isEmpty(values) ? null : values.get(0);
    }

    private record CollectionBinding(List<String> collectionNames, String primaryKbId) {

        private static CollectionBinding empty() {
            return new CollectionBinding(List.of(), null);
        }
    }

    /**
     * 停用父节点不会连带停用子节点，它们问答时还在生效
     */
    private void requireNoEnabledDescendants(String action, List<IntentNodeDO> targets) {
        requireNoDescendants(targets, node -> Objects.equals(node.getEnabled(), 1),
                action + "：节点 [%s] 下面还有启用的子节点（如：%s），请先停用它们，或者一起选中");
    }

    private void requireNoOtherDescendants(String action, List<IntentNodeDO> targets) {
        requireNoDescendants(targets, node -> true,
                action + "：节点 [%s] 下面还有子节点（如：%s），请先移走或删除它们，或者一起选中");
    }

    /**
     * 要操作的节点下面，不能有没选中、又符合条件的节点
     */
    private void requireNoDescendants(List<IntentNodeDO> targets, Predicate<IntentNodeDO> matches, String message) {
        Map<String, List<IntentNodeDO>> childrenMap = buildChildrenMap(listActiveNodes());
        Set<String> selected = targets.stream().map(IntentNodeDO::getId).collect(Collectors.toSet());
        for (IntentNodeDO target : targets) {
            List<IntentNodeDO> left = collectDescendants(target.getIntentCode(), childrenMap).stream()
                    .filter(node -> !selected.contains(node.getId()) && matches.test(node))
                    .toList();
            if (!left.isEmpty()) {
                throw new ClientException(String.format(message, target.getName(), summarizeNodeNames(left)));
            }
        }
    }

    /**
     * 父节点要存在，而且不能是自己或自己的下级，否则整条分支会从页面上消失
     */
    private void requireValidParent(String parentCode, String intentCode) {
        if (parentCode == null) {
            return;
        }
        List<IntentNodeDO> nodes = listActiveNodes();
        if (nodes.stream().noneMatch(node -> node.getIntentCode().equals(parentCode))) {
            throw new ClientException("父节点不存在或已删除: " + parentCode);
        }
        if (parentCode.equals(intentCode) || collectDescendants(intentCode, buildChildrenMap(nodes)).stream()
                .anyMatch(node -> node.getIntentCode().equals(parentCode))) {
            throw new ClientException("父节点不能是自己或自己的下级: " + parentCode);
        }
    }

    private List<IntentNodeDO> listAndValidateTargetNodes(List<String> ids) {
        Assert.notEmpty(ids, () -> new ClientException("请至少选择一个节点"));
        List<String> normalizedIds = ids.stream().filter(Objects::nonNull).distinct().collect(Collectors.toList());
        Assert.notEmpty(normalizedIds, () -> new ClientException("节点ID不能为空"));
        List<IntentNodeDO> targetNodes = intentNodeMapper.selectList(new LambdaQueryWrapper<IntentNodeDO>()
                .in(IntentNodeDO::getId, normalizedIds)
                .eq(IntentNodeDO::getDeleted, 0));
        if (targetNodes.size() != normalizedIds.size()) {
            Set<String> existingIds = targetNodes.stream().map(IntentNodeDO::getId).collect(Collectors.toSet());
            List<String> missingIds = normalizedIds.stream()
                    .filter(id -> !existingIds.contains(id))
                    .limit(5)
                    .toList();
            throw new ClientException("节点不存在或已删除: " + missingIds);
        }
        return targetNodes;
    }

    private List<IntentNodeDO> listActiveNodes() {
        return intentNodeMapper.selectList(new LambdaQueryWrapper<IntentNodeDO>()
                .eq(IntentNodeDO::getDeleted, 0));
    }

    private Map<String, List<IntentNodeDO>> buildChildrenMap(List<IntentNodeDO> nodes) {
        return nodes.stream().filter(node -> node.getParentCode() != null)
                .collect(Collectors.groupingBy(IntentNodeDO::getParentCode));
    }

    private List<IntentNodeDO> collectDescendants(String intentCode, Map<String, List<IntentNodeDO>> childrenMap) {
        if (StrUtil.isBlank(intentCode)) {
            return Collections.emptyList();
        }
        List<IntentNodeDO> result = new ArrayList<>();
        // 旧数据里可能有绕成圈的，走过的不再走
        Set<String> seen = new HashSet<>(Set.of(intentCode));
        Deque<IntentNodeDO> stack = new ArrayDeque<>(
                childrenMap.getOrDefault(intentCode, Collections.emptyList())
        );
        while (!stack.isEmpty()) {
            IntentNodeDO current = stack.pop();
            if (!seen.add(current.getIntentCode())) {
                continue;
            }
            result.add(current);
            List<IntentNodeDO> children = childrenMap.getOrDefault(current.getIntentCode(), Collections.emptyList());
            for (int i = children.size() - 1; i >= 0; i--) {
                stack.push(children.get(i));
            }
        }
        return result;
    }

    private String summarizeNodeNames(List<IntentNodeDO> nodes) {
        return nodes.stream()
                .limit(3)
                .map(item -> StrUtil.blankToDefault(item.getName(), item.getIntentCode()))
                .collect(Collectors.joining("、"));
    }

    private List<IntentNodeDO> copyNodes(List<IntentNodeDO> nodes) {
        return nodes.stream()
                .map(node -> BeanUtil.copyProperties(node, IntentNodeDO.class))
                .toList();
    }
}
