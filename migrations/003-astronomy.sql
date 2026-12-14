BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS plate_solutions (
    job_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(job_id, sequence),
    FOREIGN KEY(job_id, sequence) REFERENCES exposure_records(job_id, sequence) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS celestial_catalogs (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS celestial_objects (
    catalog_id INTEGER NOT NULL REFERENCES celestial_catalogs(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    aliases TEXT NOT NULL,
    object_type TEXT NOT NULL,
    constellation TEXT,
    ra REAL NOT NULL CHECK(ra >= 0 AND ra < 360),
    dec REAL NOT NULL CHECK(dec >= -90 AND dec <= 90),
    magnitude REAL,
    surface_brightness REAL,
    major_arcmin REAL,
    minor_arcmin REAL,
    PRIMARY KEY(catalog_id, name)
);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(3);
COMMIT;
