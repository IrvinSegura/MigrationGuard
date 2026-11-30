ALTER TABLE prices ADD COLUMN store_id bigint REFERENCES stores (id);
