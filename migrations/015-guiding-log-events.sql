BEGIN;
ALTER TABLE guide_sessions ADD COLUMN image_scale REAL;
CREATE TABLE guide_events (
 id INTEGER PRIMARY KEY,
 session_id INTEGER NOT NULL REFERENCES guide_sessions(id) ON DELETE CASCADE,
 utc REAL NOT NULL,
 event TEXT NOT NULL,
 detail TEXT NOT NULL
);
CREATE INDEX guide_events_by_session ON guide_events(session_id,utc);
INSERT INTO schema_migrations(version) VALUES(15);
COMMIT;
