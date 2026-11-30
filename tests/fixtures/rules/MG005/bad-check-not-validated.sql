-- The CHECK is still NOT VALID, so SET NOT NULL must scan the table.
ALTER TABLE prices
    ADD CONSTRAINT prices_currency_not_null CHECK (currency IS NOT NULL) NOT VALID;
ALTER TABLE prices ALTER COLUMN currency SET NOT NULL;
