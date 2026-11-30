ALTER TABLE prices
    ADD CONSTRAINT prices_currency_not_null CHECK (currency IS NOT NULL) NOT VALID;
ALTER TABLE prices VALIDATE CONSTRAINT prices_currency_not_null;
ALTER TABLE prices ALTER COLUMN currency SET NOT NULL;
ALTER TABLE prices DROP CONSTRAINT prices_currency_not_null;
