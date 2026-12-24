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

package com.nageoffer.ai.ragent.rag.service;

import com.nageoffer.ai.ragent.rag.dto.StoredFileDTO;
import org.springframework.web.multipart.MultipartFile;

import java.io.InputStream;
import java.util.Set;

/**
 * 文件存储服务
 * <p>
 * 所有知识库文档共用一个全局桶，按 {@code namespace}（= 知识库 collectionName）划分目录（key 前缀）；
 * 多模态资产落公共读资产桶
 * <p>
 * 存储引用（{@link StoredFileDTO#getUrl()} / 文档 file_url）只保留裸 key（如 {@code {namespace}/{uuid}.ext}）：
 * 桶是部署级配置常量、不写进数据，读写时按操作语义回退到对应桶（文档→知识库桶，资产→资产桶）
 */
public interface FileStorageService {

    /**
     * 上传知识库文档（流式，低内存）
     * <p>
     * 写入全局知识库桶，对象 key = {@code {namespace}/{uuid}.{ext}}，失败不会自动重试
     *
     * @param namespace 知识库命名空间（collectionName）
     */
    StoredFileDTO upload(String namespace, MultipartFile file);

    /**
     * 上传知识库文档（流式，低内存）
     *
     * @param namespace 知识库命名空间（collectionName）
     */
    StoredFileDTO upload(String namespace, InputStream content, long size, String originalFilename, String contentType);

    /**
     * 按指定名字存一张图片到资产桶，浏览器用 {@link #assetBaseUrl()} 加名字就能打开
     *
     * @param key {@code {文档 ID}/{内容摘要}.{ext}}，由入库服务起名
     */
    void putAsset(String key, byte[] content, String contentType);

    /**
     * 删除一篇文档的图片（幂等）
     *
     * @param keep 还在用、要留着的 key
     */
    void deleteAssets(String docId, Set<String> keep);

    /**
     * 打开我方文档的输入流（落知识库桶）
     *
     * @param key 对象裸 key（如 {@code {namespace}/{uuid}.ext}）
     */
    InputStream openStream(String key);

    /**
     * 删除我方文档（落知识库桶）
     *
     * @param key 对象裸 key
     */
    void deleteByUrl(String key);

    /**
     * 资产桶的公开地址前缀，以 / 结尾。要求资产桶已开公共读
     */
    String assetBaseUrl();

    /**
     * 删除知识库空间（幂等）：清空全局知识库桶下 {@code {namespace}/} 前缀的所有对象
     * <p>
     * 只删该知识库目录，绝不删桶
     *
     * @param namespace 知识库命名空间（collectionName）
     */
    void deleteKnowledgeSpace(String namespace);
}
