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

package com.nageoffer.ai.ragent.core.ingest;

import java.util.Locale;
import java.util.Set;

/**
 * 入库服务能解析的文件类型，上传时就拦下不支持的
 * <p>
 * 真正选解析器在 agent-py 的 {@code ragent_ingest/parsers/registry.py}，两边要一起改
 */
public final class SupportedFileTypes {

    private static final String OFFICE = "application/vnd.openxmlformats-officedocument.";

    /**
     * 有“规整 / 复杂”两档可选的格式，其余格式选哪档都一样
     */
    public static final Set<String> SPREADSHEETS = Set.of(OFFICE + "spreadsheetml.sheet", "application/vnd.ms-excel");

    private static final Set<String> OTHERS = Set.of(
            "application/pdf", "application/x-pdf",
            "application/msword", "application/vnd.ms-word", OFFICE + "wordprocessingml.document",
            "application/vnd.ms-powerpoint", OFFICE + "presentationml.presentation", OFFICE + "presentationml.slideshow",
            "application/x-tika-msoffice", "application/x-tika-ooxml",
            "application/csv", "application/json", "application/xml", "application/xhtml+xml", "application/rtf",
            "image/png", "image/jpeg", "image/jpg", "image/svg+xml");

    private SupportedFileTypes() {
    }

    public static boolean contains(String mimeType) {
        if (mimeType == null) {
            return false;
        }
        String mime = mimeType.split(";", 2)[0].trim().toLowerCase(Locale.ROOT);
        return mime.startsWith("text/") || SPREADSHEETS.contains(mime) || OTHERS.contains(mime);
    }
}
