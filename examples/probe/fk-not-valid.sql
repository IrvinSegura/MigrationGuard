-- After: NOT VALID is instant; VALIDATE CONSTRAINT checks the rows without blocking writes.
SET lock_timeout = '5s';
ALTER TABLE alerts ADD CONSTRAINT fk_alerts_price FOREIGN KEY (price_id) REFERENCES prices (id)
    NOT VALID;
ALTER TABLE alerts VALIDATE CONSTRAINT fk_alerts_price;
