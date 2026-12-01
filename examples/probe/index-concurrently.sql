-- After: CONCURRENTLY takes SHARE UPDATE EXCLUSIVE, which does not block reads or writes.
CREATE INDEX CONCURRENTLY idx_prices_observed_at ON prices (observed_at);
