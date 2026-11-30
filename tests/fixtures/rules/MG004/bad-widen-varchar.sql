-- Reported as a warning: safe only if the current type is a shorter varchar.
ALTER TABLE products ALTER COLUMN name TYPE varchar(200);
