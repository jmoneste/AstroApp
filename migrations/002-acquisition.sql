BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS acquisition_jobs (
    id TEXT PRIMARY KEY,
    server_id INTEGER NOT NULL REFERENCES servers(id) ON DELETE RESTRICT,
    camera INTEGER NOT NULL,
    identity TEXT NOT NULL,
    target TEXT NOT NULL,
    plan TEXT NOT NULL,
    scheduled_at REAL NOT NULL,
    state TEXT NOT NULL,
    detail TEXT,
    exposure_ends REAL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS acquisition_queue ON acquisition_jobs(state, scheduled_at);
CREATE TABLE IF NOT EXISTS exposure_records (
    job_id TEXT NOT NULL REFERENCES acquisition_jobs(id) ON DELETE RESTRICT,
    sequence INTEGER NOT NULL,
    fits_path TEXT NOT NULL UNIQUE,
    preview_path TEXT NOT NULL UNIQUE,
    metadata TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY(job_id, sequence)
);
INSERT OR IGNORE INTO schema_migrations(version) VALUES(2);
COMMIT;
