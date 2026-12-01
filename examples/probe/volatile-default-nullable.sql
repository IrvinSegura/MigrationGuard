-- After: add the column without the default (instant), set the default for new rows, and
-- backfill the existing rows in small batches in a later step (not part of this probe).
SET lock_timeout = '5s';
ALTER TABLE prices ADD COLUMN public_id uuid;
ALTER TABLE prices ALTER COLUMN public_id SET DEFAULT gen_random_uuid();
