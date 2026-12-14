-- t89：TikTok 人工复核确认记录。
-- 一条规则在一个生成版本下最多一行；重复确认由应用层按
-- (generation_id, rule_id) upsert。历史库可执行本 SQL，或直接启动 init_db()
-- （create_all 会为旧库自动补建缺失的新表）。

CREATE TABLE IF NOT EXISTS compliance_manual_reviews (
    id varchar(36) PRIMARY KEY,
    generation_id varchar(36) NOT NULL REFERENCES generations (id) ON DELETE CASCADE,
    rule_id varchar(128) NOT NULL,
    fields jsonb NOT NULL DEFAULT '[]'::jsonb,
    note varchar(1000),
    confirmed_by varchar(64) NOT NULL,
    confirmed_by_id varchar(36) REFERENCES users (id) ON DELETE SET NULL,
    confirmed_at timestamptz,
    status varchar(20) NOT NULL DEFAULT 'confirmed',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_compliance_manual_reviews_generation_rule
        UNIQUE (generation_id, rule_id)
);

CREATE INDEX IF NOT EXISTS ix_compliance_manual_reviews_generation_id
    ON compliance_manual_reviews (generation_id);
CREATE INDEX IF NOT EXISTS ix_compliance_manual_reviews_confirmed_by_id
    ON compliance_manual_reviews (confirmed_by_id);
