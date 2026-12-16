-- t128：知识图谱抽取模型真实语料表（独立于 annotations）。
-- 新库由 init_db 的 Base.metadata.create_all 建表；本迁移用于已有库补表。
CREATE TABLE IF NOT EXISTS kg_text_samples (
    id VARCHAR(36) PRIMARY KEY,
    product_id VARCHAR(36) NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    category VARCHAR(32) NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    entities JSONB NOT NULL DEFAULT '[]'::jsonb,
    relations JSONB NOT NULL DEFAULT '[]'::jsonb,
    negative BOOLEAN NOT NULL DEFAULT FALSE,
    note VARCHAR(1000),
    review_note VARCHAR(1000),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    labeler_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    reviewer_id VARCHAR(36) REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at TIMESTAMPTZ,
    split VARCHAR(8) NOT NULL DEFAULT 'train',
    source VARCHAR(16) NOT NULL DEFAULT 'real',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_kg_text_samples_product_id ON kg_text_samples (product_id);
CREATE INDEX IF NOT EXISTS ix_kg_text_samples_status ON kg_text_samples (status);
CREATE INDEX IF NOT EXISTS ix_kg_text_samples_labeler_id ON kg_text_samples (labeler_id);
CREATE INDEX IF NOT EXISTS ix_kg_text_samples_reviewer_id ON kg_text_samples (reviewer_id);
CREATE INDEX IF NOT EXISTS ix_kg_text_samples_split ON kg_text_samples (split);
