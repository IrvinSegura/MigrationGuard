-- ROLLBACK undoes a plain SET made inside the transaction.
BEGIN;
SET lock_timeout = '5s';
ROLLBACK;
ALTER TABLE prices ADD COLUMN currency text;
