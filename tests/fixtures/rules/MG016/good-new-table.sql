CREATE TABLE invoices (amount_cents bigint, quantity int);
ALTER TABLE invoices
    ADD COLUMN total_cents bigint GENERATED ALWAYS AS (amount_cents * quantity) STORED;
