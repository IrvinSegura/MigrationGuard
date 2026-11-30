ALTER TABLE prices ADD CONSTRAINT prices_amount_positive CHECK (amount > 0) NOT VALID;
ALTER TABLE prices VALIDATE CONSTRAINT prices_amount_positive;
