"""Offline object lookup backed by OpenNGC and explicitly imported catalogs."""
import csv
import math
import re
from pathlib import Path

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel, Field

from . import security
from .database import connection

router = APIRouter(prefix="/api/catalog", dependencies=[Depends(security.require_session)])
CATALOG = Path(__file__).resolve().parents[2] / "catalogs" / "OpenNGC"


IDENTIFIER = re.compile(r"(?<!\w)(SH[\s-]*2|SHARPLESS|MESSIER|M|NGC|IC|CALDWELL|C)[\s-]*0*(\d+)([A-Z]?)(?!\w)",re.I)


def designation(match):
    prefix, number, suffix = match.groups()
    prefix = {"MESSIER":"M","CALDWELL":"C","SHARPLESS":"SH2"}.get(prefix.upper(),re.sub(r"[\s-]","",prefix.upper()))
    return (prefix,int(number),suffix.upper())


def object_matches(name,aliases,term):
    exact=IDENTIFIER.fullmatch(term.strip())
    text=f"{name} {aliases or ''}"
    if exact:
        return int(any(designation(match)==designation(exact) for match in IDENTIFIER.finditer(text)))
    return int(term.casefold() in text.casefold())


def angle(text, hours=False):
    h, m, s = map(float, text.split(":"))
    value = math.copysign(abs(h) + m/60 + s/3600, -1 if text.startswith("-") else 1)
    return value*15 if hours else value


def optional_number(text):
    return float(text) if text else None


def openngc():
    import hashlib

    crosswalk=CATALOG.parent/"Caldwell"/"cross-identifications.csv"
    revision=(CATALOG/"REVISION").read_text().strip()+":aliases-v2:"+hashlib.sha256(crosswalk.read_bytes()).hexdigest()
    aliases_by_name={}
    with crosswalk.open(newline="") as file:
        for row in csv.DictReader(file):
            aliases_by_name.setdefault(row["openngc"],[]).append(f"C{row['caldwell']}")
    entries=[]
    for filename in ("NGC.csv","addendum.csv"):
        with (CATALOG/filename).open(encoding="utf-8-sig",newline="") as file:
            entries.extend(csv.DictReader(file,delimiter=";"))
    for row in entries:
        if row["Type"]!="Dup":
            continue
        for prefix in ("NGC","IC","M"):
            target=row[prefix].strip()
            if target.isdecimal():
                canonical=f"M{int(target)}" if prefix=="M" else f"{prefix}{int(target):04d}"
                aliases_by_name.setdefault(canonical,[]).append(row["Name"])
    with connection() as db:
        if db.execute("SELECT 1 FROM celestial_catalogs WHERE name='OpenNGC' AND source=?", (revision,)).fetchone():
            return
        db.execute("""INSERT INTO celestial_catalogs(name, source) VALUES('OpenNGC',?)
                      ON CONFLICT(name) DO UPDATE SET source=excluded.source""", (revision,))
        ident = db.execute("SELECT id FROM celestial_catalogs WHERE name='OpenNGC'").fetchone()[0]
        db.execute("DELETE FROM celestial_objects WHERE catalog_id=?", (ident,))
        for item in entries:
            if not item["RA"] or not item["Dec"] or item["Type"] in {"Dup", "NonEx"}:
                continue
            messier=f"M{int(item['M'])}" if item["M"] else ""
            if item["Name"]=="NGC5866":
                aliases_by_name.setdefault(item["Name"],[]).append("M102")
            ids=aliases_by_name.get(item["Name"],[])+aliases_by_name.get(messier,[])
            aliases=" ".join(filter(None,[messier,item["Common names"],item["Identifiers"],*ids]))
            db.execute("""INSERT OR IGNORE INTO celestial_objects
                (catalog_id,name,aliases,object_type,constellation,ra,dec,magnitude,surface_brightness,
                 major_arcmin,minor_arcmin,common_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (
                ident,item["Name"],aliases,item["Type"],item["Const"] or None,
                angle(item["RA"],hours=True)%360,angle(item["Dec"]),
                optional_number(item["V-Mag"]),optional_number(item["SurfBr"]),
                optional_number(item["MajAx"]),optional_number(item["MinAx"]),
                item["Common names"].split(",")[0].strip() or None))


def sharpless():
    source = "NASA HEASARC heasarc_hiiregion, Sharpless 1959 (J2000)"
    with connection() as db:
        db.execute("INSERT OR IGNORE INTO celestial_catalogs(name,source) VALUES('Sharpless',?)", (source,))
        ident = db.execute("SELECT id FROM celestial_catalogs WHERE name='Sharpless'").fetchone()[0]
        with (CATALOG.parent/"Sharpless"/"sh2.csv").open(newline="") as file:
            db.executemany("""INSERT INTO celestial_objects(catalog_id,name,aliases,object_type,ra,dec,major_arcmin)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(catalog_id,name) DO UPDATE SET ra=excluded.ra,
                dec=excluded.dec,major_arcmin=excluded.major_arcmin""",
                [(ident, f"Sh2-{row['number']}", f"Sharpless {row['number']}", "HII",
                  float(row["ra_deg"]), float(row["dec_deg"]), float(row["diameter_arcmin"]))
                 for row in csv.DictReader(file)])


@router.get("/coverage")
def coverage():
    with connection() as db:
        return [dict(row) for row in db.execute("""
            SELECT c.name,COUNT(*) AS objects,SUM(o.dec>=0) AS north,SUM(o.dec<0) AS south
            FROM celestial_objects o JOIN celestial_catalogs c ON c.id=o.catalog_id GROUP BY c.id ORDER BY c.name
        """)]


@router.get("/objects")
def lookup(q: str = Query(min_length=1, max_length=100), limit: int = Query(default=40, ge=1, le=100)):
    q = q.strip()
    with connection() as db:
        db.create_function("object_matches",3,object_matches,deterministic=True)
        return [dict(row) for row in db.execute("""
            SELECT o.*, c.name AS catalog FROM celestial_objects o JOIN celestial_catalogs c ON c.id=o.catalog_id
            WHERE object_matches(o.name,o.aliases,?)
            ORDER BY object_matches(o.name,'',?) DESC,o.name LIMIT ?
        """,(q,q,limit))] if q else []


class CustomObject(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    aliases: str = Field(default="", max_length=400)
    object_type: str = Field(default="Custom", max_length=50)
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)


@router.post("/objects", status_code=201)
def import_objects(entries: list[CustomObject] = Body(min_length=1, max_length=1000)):
    with connection() as db:
        db.execute("INSERT OR IGNORE INTO celestial_catalogs(name,source) VALUES('Custom','User import')")
        ident = db.execute("SELECT id FROM celestial_catalogs WHERE name='Custom'").fetchone()[0]
        db.executemany("""
            INSERT INTO celestial_objects(catalog_id,name,aliases,object_type,ra,dec) VALUES(?,?,?,?,?,?)
            ON CONFLICT(catalog_id,name) DO UPDATE SET aliases=excluded.aliases, object_type=excluded.object_type,
                ra=excluded.ra, dec=excluded.dec
        """, [(ident, item.name, item.aliases, item.object_type, item.ra, item.dec) for item in entries])
    return {"processed": len(entries)}
