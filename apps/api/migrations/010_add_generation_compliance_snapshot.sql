-- t166：合规结论与正文内容/检查时间/完整报告绑定，导出门禁只复用同一份结果。
ALTER TABLE generations
  ADD COLUMN IF NOT EXISTS compliance_content_hash VARCHAR(64),
  ADD COLUMN IF NOT EXISTS compliance_checked_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS compliance_report JSONB;
