-- The same change with a lock_timeout: it gives up instead of queueing everyone behind it.
SET lock_timeout = '1s';
ALTER TABLE prices ADD COLUMN discount_cents integer;
