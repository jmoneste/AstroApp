"""Resolve persistent camera names to equipment inventory entries."""
import json
import re

from .database import connection


def camera_key(name):
    normalized = re.sub(r"[^a-z0-9]", "", str(name or "").casefold())
    normalized = re.sub(r"^(zwocamera|zwoccd|zwo|playeroneastronomy|playeroneccd|playerone)", "", normalized)
    normalized = re.sub(r"(camera|pro)$", "", normalized)
    return "xena" if normalized == "xenam" else normalized


def camera_equipment(device):
    with connection() as db:
        rows = db.execute("SELECT id,manufacturer,model,properties FROM equipment WHERE category IN ('Main camera','Guide camera')").fetchall()
    key = camera_key(device)
    for row in rows:
        properties = json.loads(row["properties"])
        if key in [camera_key(properties.get("driver_model")), camera_key(row["model"]),
                   camera_key(row["manufacturer"] + " " + row["model"])]:
            return row["id"], properties
    return None, {}
