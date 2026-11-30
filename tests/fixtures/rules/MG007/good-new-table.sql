CREATE TABLE price_drafts (amount int);
ALTER TABLE price_drafts ADD CONSTRAINT drafts_amount_positive CHECK (amount > 0);
