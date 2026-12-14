BEGIN;
CREATE TABLE exposure_storage (
    job_id TEXT NOT NULL, sequence INTEGER NOT NULL, root TEXT NOT NULL,
    PRIMARY KEY(job_id, sequence),
    FOREIGN KEY(job_id, sequence) REFERENCES exposure_records(job_id, sequence) ON DELETE CASCADE
);
INSERT INTO schema_migrations VALUES(8);
COMMIT;
