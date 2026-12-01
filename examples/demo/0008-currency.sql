-- Demo: lock_timeout keeps MG010 quiet, and a suppression records an approved exception.
SET lock_timeout = '5s';

-- Metadata-only change; safe because the timeout is set.
ALTER TABLE prices ADD COLUMN currency text;

-- migrationguard:ignore MG011 reason="column unused since v2.3, see PR #42"
ALTER TABLE prices DROP COLUMN legacy_currency;

ALTER TABLE prices RENAME COLUMN amount TO amount_cents;
