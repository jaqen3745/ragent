-- v2.0.0 261223 重做数据通道：步骤固定为 解析 → 全文加工 → 分块 → 分块加工，执行结果记在分块日志里
-- 前置脚本：261223_03_drop_workflow.sql
-- 数据删掉后找不回来：t_ingestion_task、t_ingestion_task_node 是原来“流水线任务”页的执行记录
-- 想留底先备份：pg_dump -t t_ingestion_task -t t_ingestion_task_node ragent > ingestion_task.sql
-- 可重复执行

DROP TABLE IF EXISTS t_ingestion_task, t_ingestion_task_node;

ALTER TABLE t_knowledge_document_chunk_log ADD COLUMN IF NOT EXISTS steps JSONB;
COMMENT ON COLUMN t_knowledge_document_chunk_log.steps IS '每一步的状态、耗时和说明';

-- 取文件和写库不再是可配置的步骤，顺序也固定了
DELETE FROM t_ingestion_pipeline_node WHERE node_type IN ('fetcher', 'indexer');
ALTER TABLE t_ingestion_pipeline_node DROP COLUMN IF EXISTS next_node_id;

-- 分块参数改用和“直接分块”一样的名字
UPDATE t_ingestion_pipeline_node
SET settings_json = jsonb_strip_nulls(jsonb_build_object(
        'maxChars', settings_json -> 'chunkSize',
        'overlapChars', settings_json -> 'overlapSize',
        'rowsPerChunk', settings_json -> 'rowsPerChunk'))
WHERE node_type = 'chunker' AND settings_json ?| ARRAY ['strategy', 'chunkSize', 'overlapSize', 'separator'];

-- 解析规则只留下“允许哪些文件类型”，有一条写了全部就是不限制
UPDATE t_ingestion_pipeline_node
SET settings_json = jsonb_build_object('allowedTypes', CASE
        WHEN EXISTS (SELECT 1 FROM jsonb_array_elements(settings_json -> 'rules') r
                     WHERE upper(trim(r ->> 'mimeType')) IN ('*', 'ALL', 'DEFAULT')) THEN '[]'::jsonb
        ELSE COALESCE((SELECT jsonb_agg(DISTINCT CASE upper(trim(r ->> 'mimeType'))
                                                    WHEN 'MD' THEN 'MARKDOWN'
                                                    WHEN 'DOC' THEN 'WORD' WHEN 'DOCX' THEN 'WORD'
                                                    WHEN 'XLS' THEN 'EXCEL' WHEN 'XLSX' THEN 'EXCEL'
                                                    WHEN 'PPTX' THEN 'PPT' WHEN 'POWERPOINT' THEN 'PPT'
                                                    WHEN 'TXT' THEN 'TEXT'
                                                    WHEN 'PNG' THEN 'IMAGE' WHEN 'JPG' THEN 'IMAGE' WHEN 'JPEG' THEN 'IMAGE'
                                                    WHEN 'IMG' THEN 'IMAGE'
                                                    ELSE upper(trim(r ->> 'mimeType')) END)
                       FROM jsonb_array_elements(settings_json -> 'rules') r
                       WHERE trim(r ->> 'mimeType') <> ''), '[]'::jsonb) END)
WHERE node_type = 'parser' AND jsonb_typeof(settings_json -> 'rules') = 'array';
