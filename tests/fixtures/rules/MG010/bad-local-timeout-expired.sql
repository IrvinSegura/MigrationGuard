-- SET LOCAL ends with the transaction, so the second ALTER runs without a timeout.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE prices ADD COLUMN currency text;
COMMIT;
ALTER TABLE prices ADD COLUMN source text;
