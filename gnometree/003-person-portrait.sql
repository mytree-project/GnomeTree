-- SQLite 3.45.1 can report a false NOT NULL violation when ADD COLUMN
-- validates a CHECK on a REAL column with a fractional default.
-- Copy the rows with their defaults materialized and retain the original schema.
CREATE TEMP TABLE person_migration AS SELECT * FROM person;
DROP TRIGGER detach_portrait;
DROP TABLE person;
CREATE TABLE person (
    id INTEGER PRIMARY KEY,
    given TEXT NOT NULL DEFAULT '',
    surname TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    portrait INTEGER REFERENCES media(id) ON DELETE SET NULL
, sex TEXT NOT NULL DEFAULT 'unknown'
    CHECK(sex IN ('unknown','female','male')), married_surname TEXT NOT NULL DEFAULT '', crop_x REAL NOT NULL DEFAULT 0.5 CHECK(crop_x BETWEEN 0 AND 1), crop_y REAL NOT NULL DEFAULT 0.5 CHECK(crop_y BETWEEN 0 AND 1), crop_zoom REAL NOT NULL DEFAULT 1 CHECK(crop_zoom BETWEEN 1 AND 6));
INSERT INTO person(id,given,surname,notes,portrait,sex)
    SELECT id,given,surname,notes,portrait,sex FROM person_migration;
DROP TABLE person_migration;
CREATE TRIGGER detach_portrait AFTER DELETE ON person_media BEGIN
    UPDATE person SET portrait=NULL WHERE id=OLD.person_id AND portrait=OLD.media_id;
END;
