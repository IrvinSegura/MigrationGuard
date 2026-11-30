ALTER TABLE prices ADD COLUMN token text DEFAULT md5(random()::text);
