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

package com.nageoffer.ai.ragent.user.support;

import cn.hutool.crypto.digest.BCrypt;

/**
 * 密码只存 BCrypt 哈希
 */
public final class Passwords {

    private Passwords() {
    }

    public static String hash(String password) {
        return BCrypt.hashpw(password);
    }

    /**
     * 库里存的不是哈希时一律不匹配，直接交给 BCrypt 会抛异常
     */
    public static boolean matches(String password, String stored) {
        return password != null && stored != null && stored.startsWith("$2") && BCrypt.checkpw(password, stored);
    }
}
