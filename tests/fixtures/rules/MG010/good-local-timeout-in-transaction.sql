BEGIN;
SET LOCAL lock_timeout TO 5000;
ALTER TABLE prices ADD COLUMN currency text;
COMMIT;
