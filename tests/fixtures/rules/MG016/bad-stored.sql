ALTER TABLE prices
    ADD COLUMN total_cents bigint GENERATED ALWAYS AS (amount_cents * quantity) STORED;
