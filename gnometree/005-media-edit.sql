ALTER TABLE media ADD COLUMN edited_digest TEXT CHECK (edited_digest IS NULL OR type = 'image');
