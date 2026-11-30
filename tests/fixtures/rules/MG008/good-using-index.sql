CREATE UNIQUE INDEX CONCURRENTLY products_sku_idx ON products (sku);
ALTER TABLE products ADD CONSTRAINT products_sku_key UNIQUE USING INDEX products_sku_idx;
