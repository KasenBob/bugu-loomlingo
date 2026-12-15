ALTER TABLE products
  ADD COLUMN IF NOT EXISTS dataset_type VARCHAR(20) NOT NULL DEFAULT 'workflow';

-- 已有标注记录的样衣归入标注数据集；六步工作台样衣保持 workflow。
UPDATE products
SET dataset_type = 'annotation'
WHERE dataset_type = 'workflow'
  AND id IN (SELECT product_id FROM annotations);

CREATE INDEX IF NOT EXISTS ix_products_dataset_type
  ON products (dataset_type);
