-- v2.0.0 261223 删掉重复的向量索引
-- 前置脚本：261118_agent_knowledge_tool_evidence.sql
-- 旧版本建知识库时会多建一个 idx_kv_embedding_hnsw，和建表脚本里的 idx_kv_embedding 完全一样，每次入库都要写两遍
-- 只在 idx_kv_embedding 存在时才删，可重复执行

DO $$
BEGIN
    IF to_regclass('idx_kv_embedding') IS NOT NULL THEN
        DROP INDEX IF EXISTS idx_kv_embedding_hnsw;
    END IF;
END $$;
