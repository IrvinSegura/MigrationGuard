-- Before: the foreign key is validated while both tables are locked against writes.
SET lock_timeout = '5s';
ALTER TABLE alerts ADD CONSTRAINT fk_alerts_price FOREIGN KEY (price_id) REFERENCES prices (id);
