-- t93：人工复核撤销/驳回审计字段。
-- 004 已建 status；这里用 IF NOT EXISTS 兼容从 003/004 升级的旧库。
-- 历史库可执行本 SQL，或直接启动 init_db()（会幂等补列）。

ALTER TABLE compliance_manual_reviews
    ADD COLUMN IF NOT EXISTS status varchar(20) NOT NULL DEFAULT 'confirmed';

ALTER TABLE compliance_manual_reviews
    ADD COLUMN IF NOT EXISTS revoked_by varchar(64);

ALTER TABLE compliance_manual_reviews
    ADD COLUMN IF NOT EXISTS revoked_at timestamptz;

ALTER TABLE compliance_manual_reviews
    ADD COLUMN IF NOT EXISTS review_note varchar(1000);
