BEGIN;
SET lock_timeout = '5s';
COMMIT;
ALTER TABLE prices ADD COLUMN currency text;
