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

package com.nageoffer.ai.ragent.framework.exception;

import com.nageoffer.ai.ragent.framework.errorcode.BaseErrorCode;
import lombok.Getter;
import org.springframework.util.StringUtils;

/**
 * 业务异常的父类：客户端异常、服务端异常
 */
@Getter
public abstract class AbstractException extends RuntimeException {

    private final String errorCode;

    private final String errorMessage;

    protected AbstractException(String message, BaseErrorCode errorCode) {
        super(message);
        this.errorCode = errorCode.code();
        this.errorMessage = StringUtils.hasLength(message) ? message : errorCode.message();
    }
}
