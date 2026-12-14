BEGIN IMMEDIATE;
CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    role TEXT NOT NULL CHECK(role IN ('viewer','operator')),
    password_hash TEXT NOT NULL
);
ALTER TABLE sessions ADD COLUMN account_id INTEGER REFERENCES accounts(id) ON DELETE CASCADE;
INSERT INTO schema_migrations(version) VALUES(4);
COMMIT;
