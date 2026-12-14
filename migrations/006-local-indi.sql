BEGIN IMMEDIATE;
INSERT OR IGNORE INTO servers(name,url) VALUES('Local INDI equipment','indi://127.0.0.1:7624');
CREATE TABLE IF NOT EXISTS indi_devices (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    UNIQUE(name,kind)
);
UPDATE acquisition_jobs SET state='FAILED', detail='Recreate this job with the local INDI device configuration.'
WHERE state IN ('SCHEDULED','PAUSED') AND server_id IN (SELECT id FROM servers WHERE url NOT LIKE 'indi://%');
INSERT OR IGNORE INTO schema_migrations VALUES(6);
COMMIT;
