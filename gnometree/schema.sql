CREATE TABLE person (
    id INTEGER PRIMARY KEY,
    given TEXT NOT NULL DEFAULT '',
    surname TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    portrait INTEGER REFERENCES media(id) ON DELETE SET NULL
);
CREATE TABLE settings (
    id INTEGER PRIMARY KEY CHECK(id=1),
    home INTEGER REFERENCES person(id) ON DELETE SET NULL
);
INSERT INTO settings(id) VALUES(1);
CREATE TABLE relationship (
    kind TEXT NOT NULL CHECK(kind IN ('parent','sibling')),
    a INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    b INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT '',
    PRIMARY KEY(kind,a,b),
    CHECK(a<>b AND (kind<>'sibling' OR a<b))
);
CREATE INDEX relationship_reverse ON relationship(b,kind);
CREATE TRIGGER parent_acyclic BEFORE INSERT ON relationship WHEN NEW.kind='parent'
BEGIN
    SELECT RAISE(ABORT,'Relacja utworzyłaby cykl przodek–potomek.')
    WHERE NEW.a IN (WITH RECURSIVE descendants(id) AS (
        SELECT NEW.b UNION SELECT r.b FROM relationship r JOIN descendants d
        ON r.a=d.id WHERE r.kind='parent'
    ) SELECT id FROM descendants);
END;
CREATE TABLE event (
    id INTEGER PRIMARY KEY,
    type TEXT NOT NULL CHECK(type IN ('birth','death','baptism','marriage','custom')),
    title TEXT NOT NULL DEFAULT '',
    place TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE genealogical_date (
    event_id INTEGER PRIMARY KEY REFERENCES event(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('unknown','exact','before','after','about','between')),
    year INTEGER, month INTEGER, day INTEGER, end_year INTEGER, end_month INTEGER, end_day INTEGER
);
CREATE INDEX dated_events ON genealogical_date(year,month,day);
CREATE TABLE event_participant (
    event_id INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('subject','spouse','participant')),
    PRIMARY KEY(event_id,person_id)
);
CREATE INDEX participant_events ON event_participant(person_id);
CREATE TABLE media (
    id INTEGER PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    type TEXT NOT NULL CHECK(type IN ('image','pdf'))
);
CREATE TABLE person_media (
    person_id INTEGER NOT NULL REFERENCES person(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    PRIMARY KEY(person_id,media_id)
);
CREATE TABLE event_media (
    event_id INTEGER NOT NULL REFERENCES event(id) ON DELETE CASCADE,
    media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE CASCADE,
    PRIMARY KEY(event_id,media_id)
);
CREATE TABLE annotation (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL,
    media_id INTEGER NOT NULL,
    x REAL NOT NULL, y REAL NOT NULL, w REAL NOT NULL, h REAL NOT NULL,
    CHECK(x>=0 AND y>=0 AND w>0 AND h>0 AND x+w<=1.0000001 AND y+h<=1.0000001),
    FOREIGN KEY(person_id,media_id) REFERENCES person_media(person_id,media_id) ON DELETE CASCADE
);
CREATE TRIGGER detach_portrait AFTER DELETE ON person_media BEGIN
    UPDATE person SET portrait=NULL WHERE id=OLD.person_id AND portrait=OLD.media_id;
END;
CREATE VIEW spouses AS
    SELECT a.person_id AS a,b.person_id AS b,a.event_id AS event_id
    FROM event_participant a JOIN event_participant b USING(event_id)
    WHERE a.role='spouse' AND b.role='spouse' AND a.person_id<>b.person_id;
CREATE VIEW vitals AS
    SELECT e.*,p.person_id,d.kind,d.year,d.month,d.day,d.end_year,d.end_month,d.end_day
    FROM event e JOIN event_participant p ON e.id=p.event_id
    JOIN genealogical_date d ON d.event_id=e.id
    WHERE p.role='subject' AND e.type IN ('birth','death');
