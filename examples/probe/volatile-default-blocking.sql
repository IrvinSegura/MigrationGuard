-- Before: a volatile default makes PostgreSQL rewrite the table under ACCESS EXCLUSIVE.
SET lock_timeout = '5s';
ALTER TABLE prices ADD COLUMN public_id uuid DEFAULT gen_random_uuid();
