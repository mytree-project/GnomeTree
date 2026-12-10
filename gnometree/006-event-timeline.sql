ALTER TABLE event ADD COLUMN show_on_timeline INTEGER NOT NULL DEFAULT 1
    CHECK (show_on_timeline IN (0, 1));
