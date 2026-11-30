-- pg-version: 18
ALTER TABLE prices ADD CONSTRAINT prices_currency_not_null NOT NULL currency NOT VALID;
ALTER TABLE prices VALIDATE CONSTRAINT prices_currency_not_null;
ALTER TABLE prices ALTER COLUMN currency SET NOT NULL;
