-- t88：卖家资料 / 原产地 / 价格历史与活动字段。
-- 全部可空：NULL 表示“未提供”，由平台规则进 skipped；
-- init_db 有同样的幂等 ALTER，老库升级可任选其一。

ALTER TABLE products
    ADD COLUMN IF NOT EXISTS contact_name varchar(128),
    ADD COLUMN IF NOT EXISTS contact_phone varchar(64),
    ADD COLUMN IF NOT EXISTS contact_email varchar(254),
    ADD COLUMN IF NOT EXISTS contact_address varchar(500),
    ADD COLUMN IF NOT EXISTS response_time varchar(64),
    ADD COLUMN IF NOT EXISTS origin_country varchar(64),
    ADD COLUMN IF NOT EXISTS imported_goods varchar(16),
    ADD COLUMN IF NOT EXISTS price_history jsonb,
    ADD COLUMN IF NOT EXISTS market_reference_price numeric(12, 2),
    ADD COLUMN IF NOT EXISTS activity_record jsonb;
