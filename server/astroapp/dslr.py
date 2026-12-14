"""USB tethering support from the installed libgphoto2 stack."""
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from .database import connection

DRIVERS = ("indi_canon_ccd", "indi_nikon_ccd", "indi_sony_ccd")
CATALOG = Path(__file__).resolve().parents[2] / "catalogs" / "dslr-cameras.json"


def is_dslr(name):
    return bool(re.match(r"^(Canon|Nikon|Sony) DSLR(?: |$)", name or "", re.IGNORECASE))


def device_is_dslr(number):
    with connection() as db:
        row = db.execute("SELECT name FROM indi_devices WHERE id=? AND kind='camera'", (number,)).fetchone()
    return bool(row and is_dslr(row[0]))


def model_key(name):
    name = re.sub(r"\s+DSLR\b|\s*\(PTP mode\)", "", name, flags=re.IGNORECASE)
    return " ".join(name.casefold().split())


@lru_cache(maxsize=1)
def support():
    catalog = json.loads(CATALOG.read_text())
    try:
        result = subprocess.run(["gphoto2", "--list-cameras"], check=True, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12)
    except (OSError, subprocess.SubprocessError):
        return {"source": catalog["source"], "available": False, "models": []}
    installed = {model_key(name) for name in re.findall(r'"([^"\n]+)"', result.stdout)}
    return {"source": catalog["source"], "available": True,
            "models": [name for name in catalog["models"] if model_key(name) in installed]}


def supported(name):
    key = model_key(name)
    models = {model_key(model) for model in support()["models"]}
    # INDI adds a numeric instance suffix when several bodies of a brand are connected.
    return key in models or re.sub(r" \d+$", "", key) in models
