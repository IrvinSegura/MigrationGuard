-- Flyway with postgresql.transactional.lock=false: no transaction stays open.
CREATE INDEX CONCURRENTLY idx_prices_observed_at ON prices (observed_at);
