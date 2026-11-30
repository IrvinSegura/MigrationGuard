ALTER TABLE prices
    ADD CONSTRAINT fk_prices_product FOREIGN KEY (product_id) REFERENCES products (id) NOT VALID;
ALTER TABLE prices VALIDATE CONSTRAINT fk_prices_product;
