import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def database_path():
    return Path(os.environ.get("ASTROAPP_DB", "/var/lib/astroapp/astroapp.sqlite3"))


@contextmanager
def connection():
    path = database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def migrate():
    with connection() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS administrators(id INTEGER PRIMARY KEY CHECK(id=1), password_hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS app_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS equipment(id INTEGER PRIMARY KEY, category TEXT NOT NULL, manufacturer TEXT NOT NULL DEFAULT '', model TEXT NOT NULL, properties TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS servers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL UNIQUE);
        INSERT OR IGNORE INTO schema_migrations(version) VALUES (1);
        """)
        for migration in sorted((Path(__file__).resolve().parents[2] / "migrations").glob("*.sql")):
            version = int(migration.name.split("-", 1)[0])
            if not db.execute("SELECT 1 FROM schema_migrations WHERE version=?", (version,)).fetchone():
                db.executescript(migration.read_text())

        if not db.execute("SELECT 1 FROM schema_migrations WHERE version=17").fetchone():
            deduplicate_equipment(db)


def deduplicate_equipment(db):
    groups = {}
    for row in db.execute("SELECT * FROM equipment ORDER BY id").fetchall():
        key = tuple(row[name].strip().casefold() for name in ("category", "manufacturer", "model"))
        if key not in groups:
            groups[key] = row["id"], json.loads(row["properties"])
            continue
        keep, properties = groups[key]
        remove = row["id"]
        for name, value in json.loads(row["properties"]).items():
            if properties.get(name) is None:
                properties[name] = value
        db.execute("UPDATE equipment SET properties=? WHERE id=?", (json.dumps(properties), keep))
        for field in ("telescope_id", "guide_scope_id", "optical_accessory_id"):
            path = "$." + field
            db.execute("UPDATE rig_profiles SET configuration=json_set(configuration,?,?) WHERE json_extract(configuration,?)=?",
                       (path, keep, path, remove))
        db.execute("UPDATE acquisition_jobs SET plan=json_set(plan,'$.telescope_id',?) WHERE json_extract(plan,'$.telescope_id')=?", (keep, remove))
        db.execute("DELETE FROM equipment WHERE id=?", (remove,))
    # Carry over existing narrowband assignments where the saved slot name
    # identifies exactly one filter model.
    inventory = db.execute("SELECT * FROM equipment WHERE category='Filter'").fetchall()
    for row in db.execute("SELECT configuration FROM rig_profiles").fetchall():
        config = json.loads(row[0])
        wheel = config.get("slots", {}).get("efw")
        names = (config.get("device_settings") or {}).get(str(wheel), {}).get("names") or []
        for index, settings in ((config.get("centering") or {}).get("filters") or {}).items():
            if not settings.get("narrowband") or not str(index).isdigit() or int(index)>=len(names):
                continue
            name = names[int(index)].strip().casefold()
            matches = [item for item in inventory if name in (item["model"].strip().casefold(),
                       f"{item['manufacturer']} {item['model']}".strip().casefold())]
            if len(matches)==1:
                item=matches[0]
                properties = json.loads(item["properties"])
                if "narrowband" not in properties:
                    properties["narrowband"] = True
                    db.execute("UPDATE equipment SET properties=? WHERE id=?", (json.dumps(properties), item["id"]))
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS equipment_model_unique ON equipment(lower(trim(category)),lower(trim(manufacturer)),lower(trim(model)))")
    db.execute("INSERT INTO schema_migrations(version) VALUES(17)")
