BEGIN;
ALTER TABLE prices ADD COLUMN currency text;
COMMIT;
CREATE INDEX CONCURRENTLY idx_prices_currency ON prices (currency);
