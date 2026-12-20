BEGIN;
CREATE TABLE acquisition_meridian_flips (
    job_id TEXT NOT NULL REFERENCES acquisition_jobs(id) ON DELETE CASCADE,
    panel INTEGER NOT NULL,
    completed_at REAL NOT NULL,
    PRIMARY KEY(job_id,panel)
);
INSERT INTO schema_migrations(version) VALUES(16);
COMMIT;
