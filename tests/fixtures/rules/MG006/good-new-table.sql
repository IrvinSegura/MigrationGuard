CREATE TABLE price_history (id bigint PRIMARY KEY, product_id bigint NOT NULL);
ALTER TABLE price_history
    ADD CONSTRAINT fk_history_product FOREIGN KEY (product_id) REFERENCES products (id);
