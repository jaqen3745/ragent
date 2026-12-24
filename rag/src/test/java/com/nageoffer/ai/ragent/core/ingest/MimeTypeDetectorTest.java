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

import org.junit.jupiter.api.Test;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class MimeTypeDetectorTest {

    private static final String OFFICE = "application/vnd.openxmlformats-officedocument.";

    @Test
    void usesTheExtensionWhenItMatchesTheContent() {
        assertEquals("text/x-web-markdown", detect("# 标题", "a.md"));
        assertEquals("text/csv", detect("a,b", "a.csv"));
        assertEquals("text/plain", detect("其实是文本", "a.pdf"));
        assertNull(MimeTypeDetector.detect(new byte[0], "a.txt"));
    }

    @Test
    void recognisesOfficeFilesWithAWrongExtension() throws IOException {
        assertEquals(OFFICE + "spreadsheetml.sheet", MimeTypeDetector.detect(zip("[Content_Types].xml", "xl/workbook.xml"), "a.txt"));
        assertEquals(OFFICE + "wordprocessingml.document", MimeTypeDetector.detect(zip("word/document.xml"), "a.zip"));
        assertEquals("application/zip", MimeTypeDetector.detect(zip("readme.txt"), "a.zip"));
        assertEquals("application/vnd.ms-excel", MimeTypeDetector.detect(oldOffice("Workbook"), "a.csv"));
        assertEquals("application/msword", MimeTypeDetector.detect(oldOffice("WordDocument"), "a.txt"));
    }

    @Test
    void knowsWhatTheIngestServiceCanParse() {
        assertTrue(SupportedFileTypes.contains("Text/HTML; charset=utf-8"));
        assertTrue(SupportedFileTypes.contains("application/pdf"));
        assertFalse(SupportedFileTypes.contains("application/zip"));
        assertFalse(SupportedFileTypes.contains(null));
    }

    private static String detect(String content, String fileName) {
        return MimeTypeDetector.detect(content.getBytes(StandardCharsets.UTF_8), fileName);
    }

    private static byte[] zip(String... names) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (ZipOutputStream zip = new ZipOutputStream(out)) {
            for (String name : names) {
                zip.putNextEntry(new ZipEntry(name));
                zip.write(1);
            }
        }
        return out.toByteArray();
    }

    private static byte[] oldOffice(String stream) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(new byte[]{(byte) 0xD0, (byte) 0xCF, 0x11, (byte) 0xE0, (byte) 0xA1, (byte) 0xB1, 0x1A, (byte) 0xE1});
        out.write(new byte[600]);
        out.write(stream.getBytes(StandardCharsets.UTF_16LE));
        return out.toByteArray();
    }
}
