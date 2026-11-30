BEGIN;
CREATE INDEX CONCURRENTLY idx_prices_product ON prices (product_id);
COMMIT;
