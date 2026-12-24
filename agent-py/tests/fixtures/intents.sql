-- 检索基线用的意图节点、术语映射和第二个登录用户。知识库由 scripts/prepare_corpus.py 建。
BEGIN;

INSERT INTO t_user (id, username, password, role) VALUES ('2001523723396308994', 'tester', '$2a$10$2XVzB.v0rDWTfGycHrrVi.Pofot3dtnHBqb.do8/8hIO9oEVyAp0O', 'user')
ON CONFLICT (id) DO NOTHING;

DELETE FROM t_intent_node WHERE id LIKE '2098%';
INSERT INTO t_intent_node (id, intent_code, name, level, parent_code, description, examples, kind,
                           collection_name, collection_names, top_k, prompt_snippet, sort_order, enabled, create_by, update_by) VALUES
('2098000000000000001', 'kb_service', '比特严选客服', 0, NULL, '商城的售前售后规则', NULL, 0, NULL, '[]', NULL, NULL, 1, 1, 'admin', 'admin'),
('2098000000000000011', 'kb_service_return', '退换货政策', 1, 'kb_service', '退货、换货、仅退款的条件、期限、运费和退款到账', '["拆封了还能退吗","退货运费谁出"]', 0, 'bitmall_kb', '["bitmall_kb"]', NULL, '涉及期限时写明从签收次日开始算。', 1, 1, 'admin', 'admin'),
('2098000000000000012', 'kb_service_invoice', '发票说明', 1, 'kb_service', '发票类型、开具时间、换开', '["怎么开专票"]', 0, 'bitmall_kb', '["bitmall_kb"]', NULL, NULL, 2, 1, 'admin', 'admin'),
('2098000000000000013', 'kb_service_coupon', '优惠券规则', 1, 'kb_service', '优惠券类型、门槛、叠加', '["券能叠加吗"]', 0, 'bitmall_kb', '["bitmall_kb"]', 5, NULL, 3, 1, 'admin', 'admin'),
('2098000000000000002', 'kb_group', '集团信息化', 0, NULL, '集团内部的人事制度和 IT 支持', NULL, 0, NULL, '[]', NULL, NULL, 2, 1, 'admin', 'admin'),
('2098000000000000021', 'kb_group_hr', '人事', 1, 'kb_group', '考勤、休假、薪资、福利、培训、招聘', '["年假有几天","试用期多久"]', 0, 'group_kb', '["group_kb"]', NULL, '制度条款照原文回答，不要自己推算。', 1, 1, 'admin', 'admin'),
('2098000000000000022', 'kb_group_it', 'IT支持', 1, 'kb_group', '电脑、打印机、VPN、邮箱等 IT 问题', '["打印机怎么连","VPN 连不上"]', 0, 'group_kb', '["group_kb"]', NULL, NULL, 2, 1, 'admin', 'admin'),
('2098000000000000003', 'kb_oa', 'OA系统', 0, NULL, 'OA 办公系统的文档', NULL, 0, NULL, '[]', NULL, NULL, 3, 1, 'admin', 'admin'),
('2098000000000000031', 'kb_oa_security', '数据安全', 1, 'kb_oa', 'OA 系统的数据安全规范', '["OA 数据怎么加密"]', 0, 'biz_oa_kb', '["biz_oa_kb"]', NULL, NULL, 1, 1, 'admin', 'admin'),
('2098000000000000004', 'kb_ins', '互联网保险系统', 0, NULL, '互联网保险系统的文档', NULL, 0, NULL, '[]', NULL, NULL, 4, 1, 'admin', 'admin'),
('2098000000000000041', 'kb_ins_security', '数据安全', 1, 'kb_ins', '互联网保险系统的数据安全规范', '["保险系统数据怎么脱敏"]', 0, 'biz_ins_kb', '["biz_ins_kb"]', NULL, NULL, 1, 1, 'admin', 'admin');

DELETE FROM t_query_term_mapping WHERE id LIKE '2098%';
INSERT INTO t_query_term_mapping (id, source_term, target_term, match_type, priority, enabled) VALUES
('2098000000000000101', '苹果耳机', 'AirPods', 1, 10, 1),
('2098000000000000102', '专票', '增值税专用发票', 1, 20, 1),
('2098000000000000103', '年休', '年休假', 1, 30, 1),
('2098000000000000104', '停用词条', '不应出现', 1, 5, 0);

COMMIT;
