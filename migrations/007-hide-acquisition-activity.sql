BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS hidden_acquisition_activity (
    job_id TEXT PRIMARY KEY REFERENCES acquisition_jobs(id) ON DELETE CASCADE
);
INSERT OR IGNORE INTO schema_migrations VALUES(7);
COMMIT;
