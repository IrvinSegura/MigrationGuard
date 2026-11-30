-- Flyway refuses to mix this with other statements unless mixed=true.
SET lock_timeout = '5s';
CREATE INDEX CONCURRENTLY idx_prices_nested ON prices (product_id);
