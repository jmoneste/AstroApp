"""Topocentric comet positions and rates from JPL Horizons."""
import csv
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Literal

import astropy.units as u
import httpx
from astropy.coordinates import SkyCoord
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from .security import require_session

router = APIRouter(prefix="/api/comets", dependencies=[Depends(require_session)])
DESIGNATION = re.compile(r"^(?P<id>[A-Z]/[0-9]{4} [A-Z]{1,2}[0-9]{1,4}(?:-[A-Z]{1,2})?|[0-9]{1,5}[PD])(?:\s*[/=(].*)?$", re.IGNORECASE)


def designation_id(text):
    match = DESIGNATION.fullmatch(" ".join(text.strip().split()))
    if not match:
        raise ValueError("Enter a comet designation such as 29P/Schwassmann-Wachmann or C/2023 A3")
    return match["id"].upper()


class CometTracking(BaseModel):
    designation: str = Field(default="", max_length=100)
    mode: Literal["stars", "comet"] = "stars"
    manual: bool = False

    @field_validator("designation")
    @classmethod
    def normalize_designation(cls, value):
        return designation_id(value) if value else ""

    @model_validator(mode="after")
    def validate_source(self):
        if self.manual and self.mode != "stars":
            raise ValueError("Manual coordinates support tracking on stars. Comet tracking needs motion rates from Horizons.")
        if not self.manual and not self.designation:
            raise ValueError("Enter a comet designation")
        return self


class EphemerisRequest(CometTracking):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(ge=-500, le=10000)


class Ephemeris:
    def __init__(self, rows, name=None):
        if len(rows) < 2:
            raise ValueError("Horizons did not return a usable comet ephemeris")
        self.rows = rows
        self.name = name

    def at(self, stamp):
        for (before, left), (after, right) in zip(self.rows, self.rows[1:]):
            if before <= stamp <= after:
                fraction = (stamp-before).total_seconds()/(after-before).total_seconds()
                ra_delta = ((right[0]-left[0]+180) % 360)-180
                ra = (left[0]+fraction*ra_delta) % 360
                return (ra, *(a+(b-a)*fraction for a,b in zip(left[1:],right[1:])))
        raise ValueError("The comet ephemeris no longer covers the current time")


def parse_ephemeris(result):
    if "$$SOE" not in result or "$$EOE" not in result:
        raise ValueError("No unambiguous comet ephemeris. Use its exact designation, such as 1P or C/2023 A3.")
    section = result.split("$$SOE",1)[1].split("$$EOE",1)[0]
    rows = []
    try:
        for row in csv.reader(section.strip().splitlines()):
            stamp = datetime.strptime(row[0].strip(), "%Y-%b-%d %H:%M").replace(tzinfo=timezone.utc)
            position = tuple(float(row[i]) for i in range(3,7))
            if not all(math.isfinite(value) for value in position):
                raise ValueError("Non-finite ephemeris")
            rows.append((stamp, position))
    except (IndexError, ValueError) as exc:
        raise ValueError("Horizons returned an invalid ephemeris") from exc
    title = re.search(r"^Target body name:\s*([^\n{]+)", result, re.M)
    return Ephemeris(rows, title[1].strip() if title else None)


async def fetch_ephemeris(designation, latitude, longitude, elevation, stamp):
    quote = lambda value: "'" + value + "'"
    params = {
        "format":"json", "COMMAND":quote(f"DES={designation};CAP;NOFRAG"), "EPHEM_TYPE":"OBSERVER",
        "CENTER":quote("coord@399"), "COORD_TYPE":"GEODETIC",
        "SITE_COORD":quote(f"{longitude},{latitude},{elevation/1000}"),
        "START_TIME":quote((stamp-timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M")),
        "STOP_TIME":quote((stamp+timedelta(minutes=35)).strftime("%Y-%m-%d %H:%M")),
        "STEP_SIZE":quote("1 m"), "QUANTITIES":quote("1,3"), "ANG_FORMAT":"DEG",
        "CSV_FORMAT":"YES", "EXTRA_PREC":"YES",
    }
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get("https://ssd.jpl.nasa.gov/api/horizons.api", params=params)
            response.raise_for_status()
            return parse_ephemeris(response.json().get("result",""))
    except httpx.HTTPError as exc:
        raise ValueError("JPL Horizons is unavailable. Check your internet connection.") from exc


def rates(position):
    _, dec, east, north = position
    cos_dec = math.cos(math.radians(dec))
    if abs(cos_dec)<.01:
        raise ValueError("Custom equatorial tracking is unavailable this close to the celestial pole")
    return 15.041067 - east/(cos_dec*3600), north/3600


def sky(position):
    return SkyCoord(position[0]*u.deg, position[1]*u.deg, frame="icrs")


@router.post("/ephemeris")
async def lookup(body: EphemerisRequest):
    stamp = datetime.now(timezone.utc)
    try:
        data = await fetch_ephemeris(body.designation, body.latitude, body.longitude, body.elevation, stamp)
        ra, dec, east, north = data.at(stamp)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    return {"designation":body.designation,"name":data.name or body.designation,"ra":ra,"dec":dec,"east_arcsec_hour":east,"north_arcsec_hour":north,"utc":stamp.isoformat()}
