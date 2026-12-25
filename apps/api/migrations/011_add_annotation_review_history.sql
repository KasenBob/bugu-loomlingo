-- 复核历史：通过/驳回每次都归档；review_note 只保留当前待处理的驳回原因。
ALTER TABLE annotations
    ADD COLUMN IF NOT EXISTS review_history JSONB NOT NULL DEFAULT '[]'::jsonb;

-- 旧数据回填：现有 review_note 不丢，标记 legacy；已通过记录清空当前驳回原因。
UPDATE annotations
SET review_history = COALESCE(review_history, '[]'::jsonb) || jsonb_build_array(
    jsonb_build_object(
        'decision', CASE WHEN status = 'rejected' THEN 'rejected' ELSE 'legacy_note' END,
        'note', review_note,
        'reviewer', reviewer,
        'reviewer_id', reviewer_id,
        'at', reviewed_at,
        'legacy', true
    )
)
WHERE review_note IS NOT NULL AND btrim(review_note) <> '';

UPDATE annotations
SET review_note = NULL
WHERE status = 'reviewed' AND review_note IS NOT NULL;
