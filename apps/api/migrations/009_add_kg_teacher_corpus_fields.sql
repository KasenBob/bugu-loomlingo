-- t133：教师语料（reviewed Annotation → 多风格 synthetic 文本）字段扩展。
-- 旧库在 init_db 中也会幂等补列/索引/外键；本文件用于标准迁移流程。
ALTER TABLE kg_text_samples
    ALTER COLUMN source TYPE VARCHAR(32);
ALTER TABLE kg_text_samples
    ADD COLUMN IF NOT EXISTS style VARCHAR(32);
ALTER TABLE kg_text_samples
    ADD COLUMN IF NOT EXISTS annotation_id VARCHAR(36) REFERENCES annotations(id) ON DELETE SET NULL;
ALTER TABLE kg_text_samples
    ADD COLUMN IF NOT EXISTS teacher_model VARCHAR(64);

CREATE INDEX IF NOT EXISTS ix_kg_text_samples_style
    ON kg_text_samples (style);
CREATE INDEX IF NOT EXISTS ix_kg_text_samples_annotation_id
    ON kg_text_samples (annotation_id);

-- 同一标注 + 风格只允许一条教师语料；source=real 的手工语料不受约束。
CREATE UNIQUE INDEX IF NOT EXISTS uq_kg_text_samples_teacher_style
    ON kg_text_samples (annotation_id, style)
    WHERE source = 'teacher_synthetic' AND annotation_id IS NOT NULL;
