CREATE UNIQUE INDEX CONCURRENTLY price_snapshots_id_idx ON price_snapshots (id);
ALTER TABLE price_snapshots
    ADD CONSTRAINT price_snapshots_pkey PRIMARY KEY USING INDEX price_snapshots_id_idx;
