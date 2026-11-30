-- now() is STABLE: since PostgreSQL 11 the default is stored once, no rewrite.
ALTER TABLE prices ADD COLUMN created_at timestamptz NOT NULL DEFAULT now();
