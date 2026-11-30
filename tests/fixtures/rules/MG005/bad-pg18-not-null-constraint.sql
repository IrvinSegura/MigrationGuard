-- pg-version: 18
ALTER TABLE prices ADD CONSTRAINT prices_currency_not_null NOT NULL currency;
