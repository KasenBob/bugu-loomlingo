-- 女裤品类迁移：给已有 products 表补 garment_type。
-- 默认值 bra 保证历史文胸数据无需回填；上线时先执行本文件，
-- 再发布依赖该列的代码（init_db 也有同样的幂等 ALTER，作为本地开发兜底）。
ALTER TABLE products
    ADD COLUMN IF NOT EXISTS garment_type varchar(32) NOT NULL DEFAULT 'bra';

-- 按品类筛选商品时使用；当前列表未强制过滤，先建索引为后续前端筛选留口。
CREATE INDEX IF NOT EXISTS ix_products_garment_type
    ON products (garment_type);
