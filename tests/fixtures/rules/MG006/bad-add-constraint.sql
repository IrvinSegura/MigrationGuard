ALTER TABLE prices
    ADD CONSTRAINT fk_prices_product FOREIGN KEY (product_id) REFERENCES products (id);
