-- Keep saved references attached to the original record even if SQLite reuses an id.
ALTER TABLE person ADD COLUMN mention_key TEXT NOT NULL DEFAULT '';
UPDATE person SET mention_key=lower(hex(randomblob(16)));
CREATE UNIQUE INDEX person_mention_key ON person(mention_key);
CREATE TRIGGER person_mention_key AFTER INSERT ON person WHEN NEW.mention_key='' BEGIN
    UPDATE person SET mention_key=lower(hex(randomblob(16))) WHERE id=NEW.id;
END;

ALTER TABLE place ADD COLUMN mention_key TEXT NOT NULL DEFAULT '';
UPDATE place SET mention_key=lower(hex(randomblob(16)));
CREATE UNIQUE INDEX place_mention_key ON place(mention_key);
CREATE TRIGGER place_mention_key AFTER INSERT ON place WHEN NEW.mention_key='' BEGIN
    UPDATE place SET mention_key=lower(hex(randomblob(16))) WHERE id=NEW.id;
END;
