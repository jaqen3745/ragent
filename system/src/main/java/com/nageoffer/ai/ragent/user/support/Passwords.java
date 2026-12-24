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

import java.util.regex.Pattern;

/**
 * 密码只存 BCrypt 哈希
 */
public final class Passwords {

    private static final Pattern HASH = Pattern.compile("\\$2[aby]\\$\\d\\d\\$.{53}");

    private Passwords() {
    }

    public static String hash(String password) {
        return BCrypt.hashpw(password);
    }

    public static boolean matches(String password, String stored) {
        return password != null && isHashed(stored) && BCrypt.checkpw(password, stored);
    }

    public static boolean isHashed(String stored) {
        return stored != null && HASH.matcher(stored).matches();
    }
}
