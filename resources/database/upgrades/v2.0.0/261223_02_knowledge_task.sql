-- v2.0.0 261223 文档分块和删库清理改用数据库任务表，不再需要 RocketMQ
-- 前置脚本：261223_01_drop_duplicate_vector_index.sql
-- 升级前先等正在分块的文档处理完：旧版本留在 RocketMQ 里的消息新版本不会消费，
-- 没处理完的文档 30 分钟后会变成失败，重新点一次分块即可。可重复执行

CREATE TABLE IF NOT EXISTS t_knowledge_task (
    type          VARCHAR(32) NOT NULL,
    biz_id        VARCHAR(20) NOT NULL,
    payload       VARCHAR(128),
    operator      VARCHAR(64),
    status        VARCHAR(16) NOT NULL DEFAULT 'pending',
    attempts      INTEGER     NOT NULL DEFAULT 0,
    next_run_time TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    lock_owner    VARCHAR(64),
    last_error    VARCHAR(512),
    create_time   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    update_time   TIMESTAMP   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (type, biz_id)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_task_due ON t_knowledge_task (next_run_time) WHERE status <> 'failed';
COMMENT ON TABLE t_knowledge_task IS '知识库后台任务表，处理成功的会删掉';
COMMENT ON COLUMN t_knowledge_task.type IS '任务类型：document_chunk 文档分块，knowledge_base_cleanup 删库清理';
COMMENT ON COLUMN t_knowledge_task.biz_id IS '文档 ID 或知识库 ID';
COMMENT ON COLUMN t_knowledge_task.payload IS '删库清理时是知识库的 collection 名';
COMMENT ON COLUMN t_knowledge_task.operator IS '触发人用户名';
COMMENT ON COLUMN t_knowledge_task.status IS 'pending 等待，running 处理中，failed 不再重试';
COMMENT ON COLUMN t_knowledge_task.attempts IS '已处理次数';
COMMENT ON COLUMN t_knowledge_task.next_run_time IS '什么时候可以领取。处理中会不断往后推，服务崩溃后到点就能被重新领取';
COMMENT ON COLUMN t_knowledge_task.lock_owner IS '本次领取的凭证';
COMMENT ON COLUMN t_knowledge_task.last_error IS '最近一次失败原因';
