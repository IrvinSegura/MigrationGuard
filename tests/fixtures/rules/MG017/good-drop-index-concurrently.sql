-- open-transaction: Flyway's lock transaction
-- Waits only for transactions that use the table, not for every older one.
DROP INDEX CONCURRENTLY idx_prices_observed_at;
