-- A unique index built the blocking way on a schema-qualified table.
CREATE UNIQUE INDEX idx_products_sku ON catalog.products (sku);
