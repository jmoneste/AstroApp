"""Raw flat measurements and INDI illumination control."""
import asyncio
import json
import logging
import math
from dataclasses import dataclass

import numpy as np
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from . import local_indi as indi
from .database import connection

log = logging.getLogger("uvicorn.error")


class Settings(BaseModel):
    target_percent: float | None = Field(None, gt=0, le=80)
    minimum: float | None = Field(None, gt=0, le=86400)
    maximum: float | None = Field(None, gt=0, le=86400)
    panel_seconds: float | None = Field(None, gt=0, le=86400)

    @model_validator(mode="after")
    def limits(self):
        if self.minimum and self.maximum and self.minimum > self.maximum:
            raise ValueError("Minimum flat exposure exceeds maximum")
        return self


def settings(identity, new=None):
    key = "flat-settings:" + identity
    with connection() as db:
        if new is not None:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)", (key, new.model_dump_json()))
        row = db.execute("SELECT value FROM app_metadata WHERE key=?", (key,)).fetchone()
    return Settings.model_validate_json(row[0]) if row else Settings()


def family(model, sensor):
    return "294" in model or "294" in (sensor or "") or "artemis-c" in model.lower()


def target_fraction(model, sensor, config):
    if config.target_percent is not None:
        return config.target_percent / 100
    return 24000 / 65535 if family(model, sensor) else .5


def full_scale(pixels, reported):
    # Astropy applies FITS BZERO to unsigned data before returning the array.
    if pixels.dtype.kind in "ui":
        return min(reported, np.iinfo(pixels.dtype).max)
    if pixels.dtype.kind == "f" and reported > 0:
        return reported
    raise ValueError("Unsupported raw FITS pixel format")


def crop(pixels):
    if pixels.ndim != 2 or min(pixels.shape) < 6:
        raise ValueError("Automatic flats require a two-dimensional raw FITS image")
    height, width = pixels.shape
    y, x = height // 3 & ~1, width // 3 & ~1
    return pixels[y:y+height//3, x:x+width//3]


@dataclass
class Measurement:
    mean: float
    channels: dict
    saturated: bool
    scale: float

    @property
    def too_bright(self):
        return self.saturated or max(self.channels.values()) > .8 * self.scale

    def factor(self, target, offset, tolerance=.05):
        if self.too_bright:
            return .5
        if abs(self.mean - target) <= tolerance * target:
            return None
        if self.mean <= offset:
            return 2
        return (target - offset) / (self.mean - offset)


def measure(pixels, reported, pattern=None):
    data = crop(pixels)
    scale = full_scale(pixels, reported)
    mean = float(data.mean(dtype=np.float64))
    if not math.isfinite(mean) or mean < 0 or data.max() > scale:
        raise ValueError("Raw FITS values differ from the reported full scale. Check the camera capture format.")
    channels = {}
    if pattern:
        if pattern not in ("RGGB","GRBG","GBRG","BGGR"):
            raise ValueError("Unsupported flat CFA pattern")
        for i, color in enumerate(pattern):
            if color == "G":
                color = "G2" if "G1" in channels else "G1"
            channels[color] = float(data[i//2::2, i%2::2].mean(dtype=np.float64))
    else:
        channels["Mono"] = mean
    # Ignore isolated hot pixels, but reject clipping across a meaningful area.
    saturated = np.count_nonzero(data >= scale) > data.size * .001
    return Measurement(mean, channels, saturated, scale)


def dark_offset(metadata, seconds, saved_fits):
    from astropy.io import fits
    keys = ("CAMUID", "GAIN", "OFFSET", "XBINNING", "YBINNING", "READMODE", "CAPFMT", "MAXADU")
    with connection() as db:
        rows = db.execute("""SELECT job_id,sequence,metadata FROM exposure_records
            WHERE json_extract(metadata,'$.CAMUID')=? AND json_extract(metadata,'$.EXPTIME')=?
            AND json_extract(metadata,'$.IMAGETYP') IN ('Dark','Dark flat') ORDER BY created_at DESC""",
            (metadata["CAMUID"], seconds)).fetchall()
    for row in rows:
        dark = json.loads(row["metadata"])
        if any(metadata.get(k) != dark.get(k) for k in keys):
            continue
        temp = metadata.get("CCD-TEMP")
        other = dark.get("CCD-TEMP")
        if (temp is None) != (other is None) or temp is not None and abs(temp-other) > 1:
            continue
        try:
            data = fits.getdata(saved_fits(row["job_id"], row["sequence"]))
            if data.shape != (metadata["HEIGHT"], metadata["WIDTH"]):
                continue
            return float(crop(data).mean(dtype=np.float64))
        except (OSError, ValueError, LookupError):
            continue
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
    return None


FORMAT_FIELDS = {"CAPFMT": ("CCD_CAPTURE_FORMAT",), "READMODE": ("CCD_READ_MODE", "CCD_READOUT_MODE", "CCD_MODE")}


def capture_format(camera):
    _, device, _, _ = indi.selected(camera.url, camera.base+"connected")
    result = {}
    for key, fields in FORMAT_FIELDS.items():
        for field in fields:
            if field in device and device[field].enable:
                vector = device[field]
                result[key] = next((name for name, value in vector.items() if value == "On"), str(next(iter(vector.values()))))
                break
    return result


async def restore_format(camera, reference):
    requested = {key:reference[key] for key in FORMAT_FIELDS if key in reference}
    if not requested:
        return
    backend, device, _, _ = indi.selected(camera.url, camera.base+"connected")
    for key, choice in requested.items():
        if capture_format(camera).get(key) == choice:
            continue
        field = next((name for name in FORMAT_FIELDS[key] if name in device and device[name].enable), None)
        if not field:
            raise ValueError(f"Camera no longer reports the reference {key}.")
        vector = indi.vector(device,field)
        if vector.vectortype == "SwitchVector" and choice in vector:
            await switch(camera.url,device,field,choice)
        elif vector.vectortype == "NumberVector" and len(vector)==1:
            await indi.send(backend,device,field,{next(iter(vector)):float(choice)})
        else:
            raise ValueError(f"Restore the reference {key} before capturing flats.")


def reference(key, identity):
    try:
        job, sequence = key.split("/")
        sequence = int(sequence)
    except ValueError:
        raise ValueError("Select a valid light reference.") from None
    with connection() as db:
        row = db.execute("SELECT metadata FROM exposure_records WHERE job_id=? AND sequence=?",
                         (job,sequence)).fetchone()
    data = json.loads(row[0]) if row else {}
    if data.get("CAMUID") != identity or data.get("IMAGETYP") != "Light":
        raise ValueError("Select a light reference from the same camera.")
    return data


def accessories(url):
    devices = [d for d in indi.service(url).values() if d.enable and indi.device_connected(d)]
    panels = [d for d in devices if "FLAT_LIGHT_CONTROL" in d and d["FLAT_LIGHT_CONTROL"].enable]
    caps = [d for d in devices if "CAP_PARK" in d and d["CAP_PARK"].enable]
    if len(panels)>1 or len(caps)>1:
        raise ValueError("Connect only the flat panel and cap for this telescope")
    return (panels[0] if panels else None, caps[0] if caps else None)


async def switch(url, device, field, key):
    vector = indi.vector(device, field)
    if key not in vector:
        raise ValueError(f"Driver does not offer {field} {key}.")
    if vector.get(key) != "On":
        await indi.send(indi.service(url), device, field, {k:"On" if k==key else "Off" for k in vector}, wait=False)
    for _ in range(300):
        if vector.state == "Alert":
            break
        if vector.get(key) == "On" and vector.state in ("Ok","Idle"):
            return
        await asyncio.sleep(.1)
    raise ValueError(f"INDI did not confirm {field} {key}")


class Panel:
    def __init__(self, url, device):
        self.url, self.device = url, device
        self.field = "FLAT_LIGHT_INTENSITY"
        vector = indi.vector(device, self.field)
        self.key = next(iter(vector))
        desc = vector.member(self.key)
        self.low, self.high = float(desc.min), float(desc.max)
        self.step = float(desc.step) or 1
        if self.high <= self.low or self.step <= 0:
            raise ValueError("Panel intensity limits are unavailable.")
        self.level = self.low

    async def set(self, level):
        self.level = min(self.high, self.low + round((level-self.low)/self.step)*self.step)
        await indi.send(indi.service(self.url), self.device, self.field, {self.key:self.level})
        for _ in range(50):
            if math.isclose(indi.number(self.device,self.field,self.key), self.level):
                return
            await asyncio.sleep(.1)
        raise ValueError("Panel did not confirm its brightness")


async def tune(probe, fraction, seconds, low, high, panel=None):
    if panel:
        lower, upper = panel.low, panel.high
        await panel.set((lower+upper)/2)
    for attempt in range(1, 11):
        result, offset = await probe(seconds, attempt)
        target = fraction * result.scale
        if offset is not None and not 0 <= offset < target:
            raise ValueError("Matching dark mean is outside the usable range for this target")
        factor = result.factor(target, offset or 0)
        if factor is None:
            return seconds, target
        bright = factor < 1
        reason = "too bright" if bright else "too dim"
        if attempt == 10:
            raise ValueError(f"Flat still {reason} after 10 attempts. Mean {result.mean:.0f}, target {target:.0f} ADU.")
        if panel:
            previous = panel.level
            if bright:
                upper = previous
            else:
                lower = previous
            level = (lower+upper)/2
            if result.saturated:
                level = max(lower, previous/2)
            await panel.set(level)
            if panel.level == previous:
                raise ValueError(f"Flat {reason}. Panel intensity limit reached.")
        else:
            next_seconds = min(high,max(low,seconds*factor))
            if math.isclose(next_seconds,seconds,abs_tol=1e-7):
                raise ValueError(f"Flat {reason}. Exposure limit reached at {seconds:g} s.")
            seconds = next_seconds
