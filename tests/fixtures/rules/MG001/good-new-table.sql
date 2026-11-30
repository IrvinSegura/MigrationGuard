CREATE TABLE price_alerts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint NOT NULL
);
CREATE INDEX idx_price_alerts_product ON price_alerts (product_id);
