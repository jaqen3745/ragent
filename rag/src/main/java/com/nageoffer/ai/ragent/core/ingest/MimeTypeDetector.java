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

import org.apache.tika.Tika;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.core.io.InputStreamSource;

import java.io.IOException;
import java.io.InputStream;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

/**
 * 按内容和文件名识别文件类型
 * <p>
 * 只用 tika-core：它认得出“这是压缩包”“这是旧版 Office 文件”，但扩展名写错时分不清是哪一种 Office，
 * 这里补上。完整识别要引入几十 MB 的解析包，不值得
 */
public final class MimeTypeDetector {

    private static final Tika TIKA = new Tika();
    private static final Set<String> ZIPS = Set.of("application/zip", "application/x-tika-ooxml");
    private static final String OLD_OFFICE = "application/x-tika-msoffice";
    private static final String OFFICE = "application/vnd.openxmlformats-officedocument.";
    /**
     * Office 文件里正文总在最前面几项，普通压缩包不必翻完
     */
    private static final int MAX_ENTRIES = 50;

    private record Marker(String text, String mimeType) {
    }

    private static final List<Marker> ZIP_FOLDERS = List.of(
            new Marker("xl/", OFFICE + "spreadsheetml.sheet"),
            new Marker("word/", OFFICE + "wordprocessingml.document"),
            new Marker("ppt/", OFFICE + "presentationml.presentation"));

    private static final List<Marker> OLD_OFFICE_STREAMS = List.of(
            new Marker("WordDocument", "application/msword"),
            new Marker("PowerPoint Document", "application/vnd.ms-powerpoint"),
            new Marker("Workbook", "application/vnd.ms-excel"));

    private MimeTypeDetector() {
    }

    /**
     * 内容为空时返回 null
     */
    public static String detect(byte[] bytes, String fileName) {
        if (bytes == null || bytes.length == 0) {
            return null;
        }
        String mimeType = detect(new ByteArrayResource(bytes), fileName);
        return OLD_OFFICE.equals(mimeType) ? detectOldOffice(bytes) : mimeType;
    }

    public static String detect(InputStreamSource source, String fileName) {
        try (InputStream in = source.getInputStream()) {
            String mimeType = TIKA.detect(in, fileName);
            return ZIPS.contains(mimeType) ? detectZip(source, mimeType) : mimeType;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static String detectZip(InputStreamSource source, String mimeType) {
        try (ZipInputStream zip = new ZipInputStream(source.getInputStream())) {
            ZipEntry entry;
            for (int i = 0; i < MAX_ENTRIES && (entry = zip.getNextEntry()) != null; i++) {
                for (Marker folder : ZIP_FOLDERS) {
                    if (entry.getName().startsWith(folder.text())) {
                        return folder.mimeType();
                    }
                }
            }
        } catch (IOException | IllegalArgumentException e) {
            // 坏掉的压缩包，解析时会报错
        }
        return mimeType;
    }

    /**
     * 旧版 Office 是一个小文件系统，里面的文件名用 UTF-16 存
     */
    private static String detectOldOffice(byte[] bytes) {
        String content = new String(bytes, StandardCharsets.ISO_8859_1);
        for (Marker stream : OLD_OFFICE_STREAMS) {
            if (content.contains(new String(stream.text().getBytes(StandardCharsets.UTF_16LE), StandardCharsets.ISO_8859_1))) {
                return stream.mimeType();
            }
        }
        return OLD_OFFICE;
    }
}
