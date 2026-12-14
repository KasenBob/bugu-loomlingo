-- t76：目标市场 + 平台规则数据源字段。
-- 旧数据默认 GLOBAL（待选/不限定），不会自动被当成某个国家；其余列保持 NULL，
-- 表示未采集，平台规则会进 rules_skipped 交人工。init_db 有同样的幂等 ALTER。

ALTER TABLE products
    ADD COLUMN IF NOT EXISTS market_region varchar(16) NOT NULL DEFAULT 'GLOBAL',
    ADD COLUMN IF NOT EXISTS brand varchar(128),
    ADD COLUMN IF NOT EXISTS brand_authorized boolean,
    ADD COLUMN IF NOT EXISTS brand_authorization_document varchar(500),
    ADD COLUMN IF NOT EXISTS price numeric(12, 2),
    ADD COLUMN IF NOT EXISTS sale_price numeric(12, 2),
    ADD COLUMN IF NOT EXISTS shipping_fee numeric(12, 2),
    ADD COLUMN IF NOT EXISTS tax numeric(12, 2),
    ADD COLUMN IF NOT EXISTS currency varchar(8),
    ADD COLUMN IF NOT EXISTS certifications jsonb,
    ADD COLUMN IF NOT EXISTS ocr_text text,
    ADD COLUMN IF NOT EXISTS visual_analysis jsonb;

ALTER TABLE product_images
    ADD COLUMN IF NOT EXISTS width_px integer,
    ADD COLUMN IF NOT EXISTS height_px integer,
    ADD COLUMN IF NOT EXISTS video_meta jsonb;

ALTER TABLE generations
    ADD COLUMN IF NOT EXISTS market_region varchar(16);

CREATE INDEX IF NOT EXISTS ix_products_market_region
    ON products (market_region);
