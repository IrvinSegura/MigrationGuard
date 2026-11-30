CREATE TABLE stores (code text);
ALTER TABLE stores ADD CONSTRAINT stores_code_key UNIQUE (code);
