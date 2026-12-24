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

package com.nageoffer.ai.ragent.user.config;

import com.nageoffer.ai.ragent.user.support.Passwords;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * 旧版本存的是明文密码，启动时、开始接请求之前全部转成哈希，已删除的用户也转。
 * 建库脚本里的默认管理员也靠它转
 */
@Slf4j
@Component
@RequiredArgsConstructor
@SuppressWarnings({"SqlDialectInspection", "SqlNoDataSourceInspection"})
public class PlainPasswordMigration implements SmartInitializingSingleton {

    private final JdbcTemplate jdbcTemplate;

    @Override
    public void afterSingletonsInstantiated() {
        int converted = 0;
        for (Map<String, Object> user : jdbcTemplate.queryForList("SELECT id, password FROM t_user")) {
            String password = (String) user.get("password");
            if (!Passwords.isHashed(password)) {
                // 带上原密码做条件，几个实例同时启动时只有一个会改到
                converted += jdbcTemplate.update("UPDATE t_user SET password = ? WHERE id = ? AND password = ?",
                        Passwords.hash(password), user.get("id"), password);
            }
        }
        if (converted > 0) {
            log.info("已把 {} 个用户的明文密码转成哈希", converted);
        }
    }
}
