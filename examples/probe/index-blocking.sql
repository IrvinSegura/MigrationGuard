-- Before: a plain CREATE INDEX holds SHARE on prices for the whole build.
CREATE INDEX idx_prices_observed_at ON prices (observed_at);
