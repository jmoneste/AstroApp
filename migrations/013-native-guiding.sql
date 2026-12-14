BEGIN;
CREATE TABLE IF NOT EXISTS guide_profiles (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    camera INTEGER NOT NULL,
    mount INTEGER NOT NULL,
    settings TEXT NOT NULL,
    modified REAL NOT NULL,
    UNIQUE(name,camera,mount)
);
CREATE TABLE IF NOT EXISTS guide_calibrations (
    profile_id INTEGER PRIMARY KEY REFERENCES guide_profiles(id) ON DELETE CASCADE,
    context TEXT NOT NULL,
    matrix TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS guide_sessions (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES guide_profiles(id),
    mode TEXT NOT NULL,
    started REAL NOT NULL,
    ended REAL,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS guide_samples (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES guide_sessions(id) ON DELETE CASCADE,
    utc REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS guide_samples_by_session ON guide_samples(session_id,utc);
CREATE TABLE IF NOT EXISTS guide_darks (
    match_key TEXT PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES guide_profiles(id),
    filename TEXT NOT NULL UNIQUE,
    created REAL NOT NULL
);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(13);
COMMIT;
