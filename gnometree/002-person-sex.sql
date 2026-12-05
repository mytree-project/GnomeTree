ALTER TABLE person ADD COLUMN sex TEXT NOT NULL DEFAULT 'unknown'
    CHECK(sex IN ('unknown','female','male'));
