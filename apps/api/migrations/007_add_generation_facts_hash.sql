-- t115：记录生成时的商品事实指纹，属性/尺码变化后可判定旧生成 stale。
ALTER TABLE generations
  ADD COLUMN IF NOT EXISTS facts_hash VARCHAR(64);
