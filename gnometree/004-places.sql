CREATE TABLE place (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK(trim(name) <> ''),
    latitude REAL,
    longitude REAL,
    CHECK((latitude IS NULL) = (longitude IS NULL)),
    CHECK(latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180)
);
CREATE INDEX place_name ON place(name);
ALTER TABLE event ADD COLUMN place_id INTEGER REFERENCES place(id);
INSERT INTO place(name) SELECT DISTINCT trim(place) FROM event WHERE trim(place) <> '';
UPDATE event SET place_id = (SELECT id FROM place WHERE name = trim(event.place));
DROP VIEW vitals;
ALTER TABLE event DROP COLUMN place;
CREATE INDEX event_place ON event(place_id);

CREATE VIEW event_details AS
    SELECT e.*, coalesce(p.name, '') AS place, p.latitude, p.longitude,
           d.event_id, d.kind, d.year, d.month, d.day, d.end_year, d.end_month, d.end_day
    FROM event e JOIN genealogical_date d ON d.event_id=e.id
    LEFT JOIN place p ON p.id=e.place_id;
CREATE VIEW vitals AS
    SELECT e.*, p.person_id FROM event_details e JOIN event_participant p ON e.id=p.event_id
    WHERE p.role='subject' AND e.type IN ('birth','death');
