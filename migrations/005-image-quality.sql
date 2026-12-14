BEGIN IMMEDIATE;
CREATE TABLE image_quality (
    job_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY(job_id, sequence),
    FOREIGN KEY(job_id, sequence) REFERENCES exposure_records(job_id, sequence) ON DELETE CASCADE
);
INSERT INTO schema_migrations(version) VALUES(5);
COMMIT;
