BEGIN IMMEDIATE;
CREATE TABLE camera_cooling_settings (
    camera_id INTEGER PRIMARY KEY REFERENCES indi_devices(id) ON DELETE CASCADE,
    setpoint REAL NOT NULL CHECK(setpoint BETWEEN -80 AND 30)
);
INSERT INTO schema_migrations VALUES(10);
COMMIT;
