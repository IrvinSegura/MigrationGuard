-- open-transaction: Flyway's lock transaction
CREATE INDEX CONCURRENTLY idx_prices_observed_at ON prices (observed_at);
