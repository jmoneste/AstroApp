"""Offline FITS sensor measurements and capped-camera offset sweeps."""
import json

import numpy as np
from astropy.io import fits
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .acquisition import Group, Plan, archive_query, saved_fits, submit, quick_frame
from .database import connection
from .security import require_session

router = APIRouter(prefix="/api", dependencies=[Depends(require_session)])


class OffsetSweep(BaseModel):
    server_id: int = Field(ge=1)
    camera: int = Field(ge=0)
    gain: int | None = Field(default=None, ge=0)
    binning: int = Field(default=1, ge=1, le=16)
    temperature: float | None = Field(default=None, ge=-15, le=30)
    first: int = Field(default=0, ge=0, le=65535)
    step: int = Field(default=5, ge=1, le=1000)
    points: int = Field(default=8, ge=3, le=24)
    capped: bool


@router.post("/acquisition/offset-sweep", status_code=201)
async def offset_sweep(data: OffsetSweep):
    if not data.capped or data.first + data.step * (data.points - 1) > 65535:
        raise HTTPException(422, "Confirm the camera is capped and use a valid offset range")
    groups = [Group(seconds=10, count=2, frame="Dark", gain=data.gain, binning=data.binning,
                    temperature=data.temperature,
                    offset=data.first + data.step * index) for index in range(data.points)]
    return await submit(Plan(server_id=data.server_id, camera=data.camera, target="Offset calibration", groups=groups))


def sample(job, sequence):
    with fits.open(saved_fits(job, sequence), memmap=False) as image:
        data = image[0].data
        y, x = data.shape[-2:]
        y0, x0 = y//8, x//8
        ystep, xstep = max(1, (y-y0*2)//512), max(1, (x-x0*2)//512)
        return data[..., y0:y-y0:ystep, x0:x-x0:xstep].astype(np.float64)


@router.get("/acquisition/{job}/offset-estimate")
def offset_estimate(job: str):
    with connection() as db:
        job_row = db.execute("SELECT state, target FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
        rows = db.execute("SELECT sequence,metadata FROM exposure_records WHERE job_id=? ORDER BY sequence", (job,)).fetchall()
    if not job_row or job_row["target"] != "Offset calibration":
        raise HTTPException(404, "Offset sweep not found")
    if job_row["state"] != "COMPLETED":
        raise HTTPException(409, "Wait for the offset sweep to complete")
    points = {}
    for row in rows:
        frame = json.loads(row["metadata"])
        offset = frame.get("OFFSET")
        if offset is None:
            raise HTTPException(422, "Camera did not report the applied offset")
        pixels = sample(job, row["sequence"])
        points.setdefault(offset, []).append((float(np.percentile(pixels, .1)), float(np.mean(pixels <= 0))))
    results = [{"offset": offset, "low_tail_adu": min(v[0] for v in values),
                "clipped_percent": 100 * max(v[1] for v in values)}
               for offset, values in sorted(points.items()) if len(values) >= 2]
    preferred = next((row["offset"] for row in results if row["low_tail_adu"] > 0 and row["clipped_percent"] < .1), None)
    return {"offset": preferred, "points": results}


class SaveOffset(BaseModel):
    profile_id: int = Field(gt=0)


@router.post("/acquisition/{job}/save-offset")
async def save_offset(job: str, data: SaveOffset):
    from .acquisition import Camera, CameraSettings, server_url, set_camera_settings
    from .camera_defaults import camera_equipment
    offset = offset_estimate(job)["offset"]
    if offset is None:
        raise HTTPException(422, "This sweep has no recommended offset")
    with connection() as db:
        capture = db.execute("SELECT server_id,camera FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
        profile = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (data.profile_id,)).fetchone()
    if not profile:
        raise HTTPException(404, "Select a saved equipment profile")
    config = json.loads(profile[0])
    camera = Camera(server_url(capture["server_id"]), capture["camera"])
    key = str(capture["camera"])
    if capture["camera"] not in config.get("slots", {}).values():
        raise HTTPException(422, "The measured camera is not assigned to this profile")
    name = await camera.read("name")
    equipment_id, _ = camera_equipment(name)
    if equipment_id is None:
        raise HTTPException(422, "Add this camera to the equipment database first")
    await set_camera_settings(capture["server_id"], capture["camera"], CameraSettings(offset=offset))
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        entry = db.execute("SELECT properties FROM equipment WHERE id=?", (equipment_id,)).fetchone()
        profile = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (data.profile_id,)).fetchone()
        if not profile or not entry:
            raise HTTPException(409, "The camera accepted the offset. The equipment or profile was removed while saving.")
        properties, config = json.loads(entry[0]), json.loads(profile[0])
        properties["offset"] = offset
        config.setdefault("device_settings", {}).setdefault(key, {})["offset"] = offset
        db.execute("UPDATE equipment SET properties=? WHERE id=?", (json.dumps(properties), equipment_id))
        db.execute("UPDATE rig_profiles SET configuration=? WHERE id=?", (json.dumps(config), data.profile_id))
    return {"offset": offset, "camera": capture["camera"], "equipment_id": equipment_id}


def robust_variance(data):
    center = np.median(data)
    sigma = 1.4826 * np.median(np.abs(data - center))
    if sigma <= 0:
        raise ValueError("Calibration data have insufficient variation")
    return float(np.var(data[np.abs(data-center) <= 5*sigma]))


@router.get("/images/{job}/{sequence}/exposure-estimate")
def exposure_estimate(job: str, sequence: int):
    saved_fits(job, sequence)
    with connection() as db:
        frame = db.execute("""SELECT metadata, result FROM exposure_records JOIN image_quality USING(job_id, sequence)
                              WHERE job_id=? AND sequence=?""", (job, sequence)).fetchone()
        if not frame:
            raise HTTPException(404, "Analyzed light frame not found")
        light, measurement = json.loads(frame["metadata"]), json.loads(frame["result"])
        rows = db.execute(f"""SELECT e.job_id, e.sequence, e.metadata {archive_query(db)}
                             WHERE d.job_id IS NULL AND fits_available(s.root,e.fits_path) AND json_extract(metadata,'$.INSTRUME')=?
                             AND json_extract(metadata,'$.IMAGETYP') IN ('Bias','Dark','Flat')
                             ORDER BY created_at DESC LIMIT 1500""", (light["INSTRUME"],)).fetchall()
    matched = {"Bias": [], "Flat": [], "Dark": []}
    fields = ("CAMUID", "GAIN", "OFFSET", "XBINNING", "YBINNING", "READMODE")
    for row in rows:
        info = json.loads(row["metadata"])
        if any(info.get(key) != light.get(key) for key in fields):
            continue
        if "CCD-TEMP" in light and abs(info.get("CCD-TEMP", float("inf")) - light["CCD-TEMP"]) > 2:
            continue
        matched[info["IMAGETYP"]].append((row["job_id"], row["sequence"], info))
    if len(matched["Bias"]) < 2 or len(matched["Flat"]) < 2 or not matched["Dark"]:
        raise HTTPException(422, "Capture two bias frames, two evenly illuminated flats at the same duration, and a dark matching this light. Use the same camera, gain, offset, binning and temperature.")
    try:
        def pixels(record):
            return sample(*record[:2])
        t = light["EXPTIME"]
        dark = next((row for row in matched["Dark"] if abs(row[2]["EXPTIME"] - t) <= .001), None)
        if not dark:
            raise ValueError("Capture a dark with the same exposure duration as this light")
        f1 = matched["Flat"][0]
        f2 = next((row for row in matched["Flat"][1:] if row[2]["EXPTIME"] == f1[2]["EXPTIME"] and
                   row[2].get("FILTER") == f1[2].get("FILTER")), None)
        if not f2:
            raise ValueError("Two flats must share exposure duration and filter")
        b1,b2 = map(pixels, matched["Bias"][:2])
        a1,a2 = pixels(f1),pixels(f2)
        pedestal = (np.median(b1)+np.median(b2))/2
        signal = (np.median(a1)+np.median(a2))/2 - pedestal
        if abs(np.median(a1)-np.median(a2)) > .02*signal:
            raise ValueError("Flat illumination changed by more than 2%")
        max_adu = light.get("MAXADU")
        if max_adu and max(np.percentile(a1,99),np.percentile(a2,99)) >= .9*max_adu:
            raise ValueError("Use flats well below saturation")
        if max_adu and signal < .1*max_adu:
            raise ValueError("Use brighter flats to measure the camera response")
        variance = robust_variance(b1-b2)/2
        photon_variance = robust_variance(a1-a2)/2 - variance
        sky_adu = measurement["background_adu"] - float(np.median(pixels(dark)))
        if min(signal, photon_variance, sky_adu, variance) <= 0:
            raise ValueError("The calibration files or light lack sufficient measurable signal")
        gain = signal/photon_variance
        read_noise = np.sqrt(variance)*gain
        sky_rate = sky_adu*gain/t
        return {"background_adu": measurement["background_adu"], "sky_electrons_per_pixel_second": float(sky_rate),
                "conversion_gain_e_per_adu": float(gain), "read_noise_e": float(read_noise),
                "read_noise_threshold_seconds": float(10*read_noise**2/sky_rate),
                "saturated_pixels_percent": measurement["saturated_percent"]}
    except (ValueError,TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/images/{job}/{sequence}/single-frame-exposure")
def single_frame_exposure(job: str, sequence: int):
    """Estimate headroom and brightness from one linear light frame."""
    path = saved_fits(job, sequence)
    with fits.open(path, memmap=False) as image:
        header = image[0].header
        if header.get("IMAGETYP") != "Light":
            raise HTTPException(422, "Select a light exposure taken under the conditions you want to measure")
        duration, ceiling = header.get("EXPTIME"), header.get("MAXADU")
        if not duration or not ceiling:
            raise HTTPException(422, "The FITS needs exposure duration and the maximum recorded ADU")
    return estimate_from_pixels(sample(job, sequence), duration, ceiling)


@router.get("/quick-preview/{job}/1/single-frame-exposure")
def quick_exposure_estimate(job: str):
    frame, _, pixels, _ = quick_frame(job)
    return estimate_from_pixels(pixels, frame["metadata"]["EXPTIME"], frame["metadata"]["MAXADU"])


def estimate_from_pixels(values, duration, ceiling):
    values = values[np.isfinite(values)]
    if not values.size:
        raise HTTPException(422, "The exposure contains no valid pixels")
    from astropy.stats import sigma_clipped_stats
    _, sky, noise = sigma_clipped_stats(values, sigma=3, maxiters=5)
    bright = float(np.percentile(values, 99.9))
    saturation = 100 * float(np.mean(values >= ceiling))
    # Both projections assume code zero approximates the bias pedestal. Treat them
    # as brightness/headroom heuristics rather than calibrated electron rates.
    sky_limit = duration * .15 * ceiling / max(float(sky), 1)
    highlight_limit = duration * .85 * ceiling / max(bright, 1)
    suggested = min(sky_limit, highlight_limit, duration * 4, 86400)
    if saturation >= .1:
        suggested = min(suggested, duration * .75)
    return {"current_seconds": duration, "suggested_seconds": round(max(.001, suggested), 3),
            "sky_adu": float(sky), "background_noise_adu": float(noise),
            "bright_percentile_adu": bright, "clipped_percent": saturation,
            "limit": "highlight headroom" if highlight_limit <= sky_limit or saturation >= .1 else "sky background"}
