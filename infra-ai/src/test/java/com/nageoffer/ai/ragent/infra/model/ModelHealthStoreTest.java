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

package com.nageoffer.ai.ragent.infra.model;

import com.nageoffer.ai.ragent.infra.config.AIModelProperties;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ModelHealthStoreTest {

    private static final String MODEL_ID = "mock-model";

    @Test
    void staleHalfOpenPermitCannotReleaseCurrentPermit() {
        AIModelProperties properties = new AIModelProperties();
        properties.getSelection().setFailureThreshold(1);
        properties.getSelection().setOpenDurationMs(0L);
        ModelHealthStore healthStore = new ModelHealthStore(properties);

        healthStore.markFailure(MODEL_ID);
        ModelHealthStore.CallPermit permit1 = healthStore.allowCall(MODEL_ID);
        assertNotNull(permit1);
        assertTrue(permit1.halfOpenToken() > 0);
        healthStore.markFailure(MODEL_ID);
        ModelHealthStore.CallPermit permit2 = healthStore.allowCall(MODEL_ID);
        assertNotNull(permit2);
        assertTrue(permit2.halfOpenToken() > 0);
        healthStore.releaseHalfOpenPermit(permit1);

        assertNull(healthStore.allowCall(MODEL_ID));
        assertTrue(healthStore.isUnavailable(MODEL_ID));
    }
}
