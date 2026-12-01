-- Metadata-only change: about a millisecond, but it needs ACCESS EXCLUSIVE on prices.
ALTER TABLE prices ADD COLUMN discount_cents integer;
