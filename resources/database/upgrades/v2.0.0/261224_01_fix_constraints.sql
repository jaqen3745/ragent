-- v2.0.0 261224 修正唯一约束和操作人列的长度
-- 前置脚本：261223_04_ingestion_pipeline.sql
-- 可重复执行，不改数据

-- 逻辑删除的行还占着名字，删掉后用同名再建会报错。改成只约束未删除的行
ALTER TABLE t_user DROP CONSTRAINT IF EXISTS uk_user_username;
CREATE UNIQUE INDEX IF NOT EXISTS uk_user_username ON t_user (username) WHERE deleted = 0;
ALTER TABLE t_knowledge_base DROP CONSTRAINT IF EXISTS uk_collection_name;
CREATE UNIQUE INDEX IF NOT EXISTS uk_collection_name ON t_knowledge_base (collection_name) WHERE deleted = 0;
ALTER TABLE t_ingestion_pipeline DROP CONSTRAINT IF EXISTS uk_ingestion_pipeline_name;
CREATE UNIQUE INDEX IF NOT EXISTS uk_ingestion_pipeline_name ON t_ingestion_pipeline (name) WHERE deleted = 0;

-- 这些列存的是用户名，用户名最长 64
ALTER TABLE t_knowledge_base ALTER COLUMN created_by TYPE VARCHAR(64), ALTER COLUMN updated_by TYPE VARCHAR(64);
ALTER TABLE t_knowledge_document ALTER COLUMN created_by TYPE VARCHAR(64), ALTER COLUMN updated_by TYPE VARCHAR(64);
ALTER TABLE t_knowledge_chunk ALTER COLUMN created_by TYPE VARCHAR(64), ALTER COLUMN updated_by TYPE VARCHAR(64);
ALTER TABLE t_intent_node ALTER COLUMN create_by TYPE VARCHAR(64), ALTER COLUMN update_by TYPE VARCHAR(64);
ALTER TABLE t_ingestion_pipeline ALTER COLUMN created_by TYPE VARCHAR(64), ALTER COLUMN updated_by TYPE VARCHAR(64);
ALTER TABLE t_ingestion_pipeline_node ALTER COLUMN created_by TYPE VARCHAR(64), ALTER COLUMN updated_by TYPE VARCHAR(64);
