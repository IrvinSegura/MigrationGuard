-- Demo migration with three dangerous statements and two safe ones.
BEGIN;

CREATE TABLE price_alerts (id bigint PRIMARY KEY, product_id bigint NOT NULL);
CREATE INDEX idx_price_alerts_product ON price_alerts (product_id);

CREATE INDEX idx_prices_product ON prices (product_id);

ALTER TABLE prices ADD COLUMN public_id uuid NOT NULL DEFAULT gen_random_uuid();

ALTER TABLE prices
    ADD CONSTRAINT fk_prices_product FOREIGN KEY (product_id) REFERENCES products (id);

COMMIT;
