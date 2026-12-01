-- After: a NOT VALID check is instant, VALIDATE scans under SHARE UPDATE EXCLUSIVE, and
-- SET NOT NULL then trusts the validated check and skips the scan (PostgreSQL 12+).
SET lock_timeout = '5s';
ALTER TABLE prices ADD CONSTRAINT prices_fx_rate_not_null CHECK (fx_rate IS NOT NULL) NOT VALID;
ALTER TABLE prices VALIDATE CONSTRAINT prices_fx_rate_not_null;
ALTER TABLE prices ALTER COLUMN fx_rate SET NOT NULL;
ALTER TABLE prices DROP CONSTRAINT prices_fx_rate_not_null;
