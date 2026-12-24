"""Database-backed filter slot assignments and measured absolute focus positions."""
import json

from .database import connection


def read(wheel, names):
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key=?", (f"filter_settings:{wheel}",)).fetchone()
    saved = json.loads(row[0]) if row else []
    return [saved[i] if i < len(saved) and saved[i]["name"] == name else
            {"name": name, "filter_id": None, "position": None, "narrowband": False}
            for i, name in enumerate(names)]


def from_inventory(ids, positions):
    with connection() as db:
        inventory = {row["id"]: row for row in db.execute("SELECT * FROM equipment WHERE category='Filter'")}
    slots = []
    for ident, position in zip(ids, positions, strict=True):
        if ident is None:
            slots.append({"name": "NONE", "filter_id": None, "position": None, "narrowband": False})
            continue
        if ident not in inventory:
            raise ValueError("Select each installed filter from the Equipment Database")
        item = inventory[ident]
        name = f"{item['manufacturer']} {item['model']}".strip()
        if len(name) > 64:
            raise ValueError("Filter name exceeds the driver limit of 64 characters")
        slots.append({"name": name, "filter_id": ident, "position": position,
                      "narrowband": json.loads(item["properties"]).get("narrowband") is True})
    return slots


def save(wheel, slots, *, profile_id=None):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)", (f"filter_settings:{wheel}", json.dumps(slots)))
        if profile_id is None:
            row = db.execute("SELECT value FROM app_metadata WHERE key='active_rig_profile'").fetchone()
            profile_id = int(row[0]) if row else None
        row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (profile_id,)).fetchone()
        if row:
            config = json.loads(row[0])
            if config.get("slots", {}).get("efw") == wheel:
                settings = config.setdefault("device_settings", {}).setdefault(str(wheel), {})
                settings.update(names=[slot["name"] for slot in slots], filtersettings=slots)
                centering = config.setdefault("centering", {"probe": 3, "tolerance": 30})
                filters = centering.setdefault("filters", {})
                for i, slot in enumerate(slots):
                    filter_settings = filters.setdefault(str(i), {})
                    filter_settings["narrowband"] = slot["narrowband"]
                db.execute("UPDATE rig_profiles SET configuration=? WHERE id=?", (json.dumps(config), profile_id))
