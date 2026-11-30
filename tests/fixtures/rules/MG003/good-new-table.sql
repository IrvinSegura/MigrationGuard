CREATE TABLE sessions (user_id bigint NOT NULL);
ALTER TABLE sessions ADD COLUMN id uuid DEFAULT gen_random_uuid();
