BEGIN IMMEDIATE;
ALTER TABLE celestial_objects ADD COLUMN common_name TEXT;
INSERT INTO schema_migrations(version) VALUES(12);
COMMIT;
