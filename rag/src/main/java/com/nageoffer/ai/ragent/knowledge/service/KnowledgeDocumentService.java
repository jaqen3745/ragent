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

package com.nageoffer.ai.ragent.knowledge.service;

import com.baomidou.mybatisplus.core.metadata.IPage;
import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentPageRequest;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentUploadRequest;
import com.nageoffer.ai.ragent.knowledge.controller.request.KnowledgeDocumentUpdateRequest;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentVO;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentChunkLogVO;
import com.nageoffer.ai.ragent.knowledge.controller.vo.KnowledgeDocumentSearchVO;
import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import org.springframework.web.multipart.MultipartFile;

import java.util.List;

/**
 * 知识库文档服务接口
 */
public interface KnowledgeDocumentService {

    /**
     * 上传文档
     *
     * @param kbId         知识库 ID
     * @param requestParam 请求对象参数
     * @param file         待上传的文件
     * @return 知识库文档视图对象
     */
    KnowledgeDocumentVO upload(String kbId, KnowledgeDocumentUploadRequest requestParam, MultipartFile file);

    /**
     * 开始文档分块（校验状态并登记后台任务，立即返回）
     *
     * @param docId 文档 ID
     */
    void startChunk(String docId);

    /**
     * 执行文档分块，由后台任务调用。可以重复执行，每次整体替换旧的分块和向量；失败时抛异常，文档仍是分块中
     *
     * @param docId 文档 ID
     */
    void executeChunk(String docId);

    /**
     * 换成新抓取的文件重新分块，由定时刷新调用，文档要已经标成分块中。失败时抛异常，旧文件和旧分块不动
     *
     * @param docId     文档 ID
     * @param newFile   新文件
     * @param onSuccess 和“标成成功、换成新文件”在同一个事务里执行
     */
    void executeRefresh(String docId, StoredFileDTO newFile, Runnable onSuccess);

    /**
     * 把分块中的文档标成分块失败，后台任务放弃重试时调用。不在分块中的不动
     *
     * @param docId 文档 ID
     */
    void markChunkFailed(String docId);

    /**
     * 删除文档
     *
     * @param docId 文档 ID
     */
    void delete(String docId);

    /**
     * 获取文档详情
     *
     * @param docId 文档 ID
     * @return 知识库文档视图对象
     */
    KnowledgeDocumentVO get(String docId);

    /**
     * 换文件后清理：没写在这篇文档上的都删掉。
     * 以数据库里写的为准，因为事务提交了但没收到回执时，按成功失败来删会误删正在用的。失败只记日志
     *
     * @param docId    文档 ID
     * @param fileUrls 旧文件和新文件
     */
    void deleteUnusedFiles(String docId, List<String> fileUrls);

    /**
     * 更新文档信息。来源地址变了会当场重新抓取，抓不到就什么都不改；抓到的新文件要再分一次块才生效
     *
     * @param docId        文档 ID
     * @param requestParam 更新请求参数
     */
    void update(String docId, KnowledgeDocumentUpdateRequest requestParam);

    /**
     * 分页查询文档
     *
     * @param kbId         知识库 ID
     * @param requestParam 筛选参数
     * @return 文档分页结果
     */
    IPage<KnowledgeDocumentVO> page(String kbId, KnowledgeDocumentPageRequest requestParam);

    /**
     * 启用或禁用文档
     *
     * @param docId   文档 ID
     * @param enabled 是否启用
     */
    void enable(String docId, boolean enabled);

    /**
     * 搜索文档（用于全局检索建议）
     *
     * @param keyword 关键词
     * @param limit   最大返回数量
     * @return 文档列表
     */
    List<KnowledgeDocumentSearchVO> search(String keyword, int limit);

    /**
     * 查询文档分块日志
     *
     * @param docId 文档 ID
     * @param page  分页参数
     * @return 分块日志分页结果
     */
    IPage<KnowledgeDocumentChunkLogVO> getChunkLogs(String docId, Page<KnowledgeDocumentChunkLogVO> page);

    /**
     * 预览 markdown 文档内容
     *
     * @param docId 文档 ID
     * @return markdown 原始文本内容
     */
    String preview(String docId);
}
