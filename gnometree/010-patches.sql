-- Older copies already share a random 128-bit mention key. Preserve it verbatim
-- for links and derive the same v4 UUID in each independently migrated copy.
ALTER TABLE person ADD COLUMN uuid TEXT NOT NULL DEFAULT '';
UPDATE person SET uuid=substr(mention_key,1,12)||'4'||substr(mention_key,14,3)||
    substr('89ab',1+(instr('0123456789abcdef',substr(mention_key,17,1))-1)%4,1)||substr(mention_key,18);
CREATE UNIQUE INDEX person_uuid ON person(uuid);
CREATE TRIGGER generate_person_uuid AFTER INSERT ON person WHEN NEW.uuid='' BEGIN
    UPDATE person SET uuid=lower(hex(randomblob(6))||'4'||substr(hex(randomblob(2)),2)||
        substr('89ab',1+(random() & 3),1)||substr(hex(randomblob(8)),2)) WHERE id=NEW.id;
END;
CREATE TABLE person_alias (
    uuid TEXT PRIMARY KEY NOT NULL,
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE
);

-- Empty for ordinary documents.
CREATE TABLE patch_info (kind TEXT PRIMARY KEY CHECK(kind='patch') NOT NULL, version INTEGER NOT NULL);
CREATE TABLE patch_person (
    person_id INTEGER PRIMARY KEY REFERENCES person(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('full','anchor'))
);
