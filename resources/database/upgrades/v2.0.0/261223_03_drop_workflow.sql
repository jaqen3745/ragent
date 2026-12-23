-- v2.0.0 261223 删掉 Workflow 问答链路的表和提示词，已经没有代码在用
-- 前置脚本：261223_02_knowledge_task.sql
-- 数据删掉后找不回来：t_conversation、t_message 是旧问答页的会话记录，Agent 的会话在 t_agent_conversation、t_agent_message，不受影响
-- 想留底先备份：
--   pg_dump -t t_conversation -t t_conversation_summary -t t_message -t t_message_feedback -t t_rag_trace_run -t t_rag_trace_node ragent > workflow.sql
-- 可重复执行

DROP TABLE IF EXISTS t_conversation, t_conversation_summary, t_message, t_message_feedback, t_rag_trace_run, t_rag_trace_node;

DELETE FROM t_agent_prompt WHERE slot_key IN ('SYSTEM_CHAT', 'KB_ANSWER', 'CONVERSATION_SUMMARY', 'RECOMMENDED_QUESTIONS');
