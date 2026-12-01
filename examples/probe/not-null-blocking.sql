-- Before: SET NOT NULL scans the whole table under ACCESS EXCLUSIVE.
SET lock_timeout = '5s';
ALTER TABLE prices ALTER COLUMN fx_rate SET NOT NULL;
