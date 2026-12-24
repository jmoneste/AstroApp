"""Offline celestial geometry and local Astrometry.net integration."""
import asyncio
import base64
import json
import io
import math
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Literal
from datetime import datetime, timedelta, timezone

import astropy.units as u
import numpy as np
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, get_sun
from astropy.io import fits
from astropy.time import Time
from astropy.wcs import WCS
from fastapi import APIRouter, Depends, HTTPException, Query, Response, Request
from pydantic import AwareDatetime, BaseModel, Field

from . import diagnostic_trace
from . import security
from .acquisition import roots
from .database import connection

router = APIRouter(prefix="/api", dependencies=[Depends(security.require_session)])
solver_lock = asyncio.Lock()
active_solver = None
solver_aborted = False


class Coordinates(BaseModel):
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)

    def sky(self):
        return SkyCoord(self.ra * u.deg, self.dec * u.deg, frame="icrs")


class Visibility(Coordinates):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(default=0, ge=-500, le=10000)
    start: AwareDatetime
    min_altitude: float = Field(default=25, ge=-10, le=90)


@router.post("/astronomy/visibility")
def visibility(data: Visibility):
    location = EarthLocation.from_geodetic(data.longitude*u.deg, data.latitude*u.deg, data.elevation*u.m)
    times = Time(data.start) + np.arange(97) * 15 * u.minute
    frame = AltAz(obstime=times, location=location)
    altaz = data.sky().transform_to(frame)
    sun = get_sun(times).transform_to(frame)
    return [{"utc": utc, "altitude": float(alt), "azimuth": float(az),
             "astronomical_darkness": bool(solar < -18),
             "above_minimum": bool(alt >= data.min_altitude)}
            for utc, alt, az, solar in zip(times.utc.isot, altaz.alt.deg, altaz.az.deg, sun.alt.deg)]


class Mosaic(Coordinates):
    columns: int = Field(ge=1, le=15)
    rows: int = Field(ge=1, le=15)
    fov_x: float = Field(gt=0, le=45)
    fov_y: float = Field(gt=0, le=45)
    overlap: float = Field(default=0.18, ge=0, lt=0.9)
    rotation: float = Field(default=0, ge=-360, le=360)
    serpentine: bool = True


@router.post("/astronomy/mosaic")
def mosaic(data: Mosaic):
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [data.ra, data.dec]
    wcs.wcs.crpix = [1, 1]
    angle = np.deg2rad(data.rotation)
    wcs.wcs.pc = [[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]]
    width, height = np.rad2deg(2 * np.tan(np.deg2rad([data.fov_x, data.fov_y]) / 2))
    spacing = 1 - data.overlap
    panels = []
    for row in range(data.rows):
        columns = list(range(data.columns))
        if data.serpentine and row % 2:
            columns.reverse()
        for column in columns:
            x = (column - (data.columns - 1)/2) * width * spacing
            y = ((data.rows - 1)/2 - row) * height * spacing
            ra, dec = wcs.pixel_to_world_values(x, y)
            offsets = np.array([[x-width/2, x+width/2, x+width/2, x-width/2],
                                [y-height/2, y-height/2, y+height/2, y+height/2]])
            corners = wcs.pixel_to_world_values(*offsets)
            plane = wcs.wcs.pc @ offsets
            panels.append({"row": row+1, "column": column+1, "ra": float(ra),
                           "dec": float(dec), "corners": np.transpose(corners).tolist(), "plane_corners": plane.T.tolist()})
    return panels


class Solve(BaseModel):
    job: str
    sequence: int = Field(ge=1)
    timeout: int = Field(default=120, ge=10, le=600)
    downsample: int = Field(default=2, ge=1, le=8)
    coordinates: Coordinates | None = None
    radius: float = Field(default=8, gt=0, le=90)
    scale: float | None = Field(default=None, gt=0, le=120)
    narrowband: bool = False


def solution(path, seconds):
    header = fits.getheader(path)
    width, height = header.get("IMAGEW"), header.get("IMAGEH")
    if not width or not height:
        raise ValueError("Solver WCS does not specify the frame dimensions")
    # Solver WCS sidecars are header-only. Report the associated frame size to Astropy.
    header["NAXIS"] = 2
    header["NAXIS1"], header["NAXIS2"] = width, height
    wcs = WCS(header).celestial
    x, y = (width - 1) / 2, (height - 1) / 2
    center = wcs.pixel_to_world(x, y)
    top = wcs.pixel_to_world(x, y+1)
    right = wcs.pixel_to_world(x+1, y)
    left_edge, right_edge = wcs.pixel_to_world([-.5, width-.5], [y, y])
    bottom_edge, top_edge = wcs.pixel_to_world([x, x], [-.5, height-.5])
    corners=wcs.pixel_to_world([-.5,width-.5,width-.5,-.5],[-.5,-.5,height-.5,height-.5]).icrs
    return {"corners_icrs_deg":list(map(list,zip(corners.ra.deg.tolist(),corners.dec.deg.tolist()))),
            "ra_icrs_deg": float(center.icrs.ra.deg), "dec_icrs_deg": float(center.icrs.dec.deg),
            "positive_y_angle_at_center_deg_east_of_north": float(center.position_angle(top).deg),
            "scale_arcsec_per_pixel": [center.separation(right).arcsec, center.separation(top).arcsec],
            "fov_deg": [left_edge.separation(right_edge).deg, bottom_edge.separation(top_edge).deg],
            "parity": "positive" if np.linalg.det(wcs.pixel_scale_matrix) < 0 else "negative",
            "elapsed_seconds": seconds, "wcs": dict(wcs.to_header(relax=True))}


@router.post("/astronomy/solve")
async def solve(data: Solve):
    command = shutil.which("solve-field")
    if not command:
        raise HTTPException(503, "Astrometry.net solve-field is not installed")
    from .acquisition import saved_fits

    source = saved_fits(data.job, data.sequence)
    from .mount_workflows import solve_defaults
    if solve_defaults().narrowband:
        data = data.model_copy(update={"narrowband": True})
    result = await solve_path(source, data)
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO plate_solutions VALUES(?,?,?)",
                   (data.job,data.sequence,json.dumps(result)))
    header = await asyncio.to_thread(fits.getheader, source)
    matches = await asyncio.to_thread(matched_objects, result, header["NAXIS1"], header["NAXIS2"])
    return {**result, "objects": [{"id": row["name"], "name": row["common_name"], "ra": row["ra"], "dec": row["dec"]}
                                  for _, _, row in matches]}


@router.post("/astronomy/abort-solve")
async def abort_solve():
    global solver_aborted
    if not solver_lock.locked():
        return {"aborted": False}
    solver_aborted = True
    if active_solver is None or active_solver.returncode is not None:
        return {"aborted": True}
    import signal
    try:
        os.killpg(active_solver.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return {"aborted": True}


solver_status = {}

def solver_progress():
    return solver_status.copy() if solver_lock.locked() else None


def narrowband_source_list(source, destination):
    """Extract a flux-ranked FITS XY list from a faint, noisy narrowband field.

    Remove Bayer pedestal discontinuities and isolated hot pixels before
    matched filtering. Coordinates stay on the native, unresampled FITS grid.
    """
    from scipy.ndimage import gaussian_filter, maximum_filter, median_filter

    pixels, header = fits.getdata(source, header=True)
    pixels = np.asarray(pixels, dtype=np.float32)
    if pixels.ndim != 2:
        raise ValueError("Narrowband solving requires a two-dimensional image")
    height, width = pixels.shape
    if min(height, width) < 32:
        raise ValueError("Narrowband image is too small")
    if not np.isfinite(pixels).all():
        pixels = np.nan_to_num(pixels, nan=float(np.nanmedian(pixels)), posinf=0, neginf=0)
    if header.get("BAYERPAT") in ("RGGB", "BGGR", "GRBG", "GBRG"):
        for row in range(2):
            for column in range(2):
                plane = pixels[row::2, column::2]
                plane -= np.median(plane)
    clean = median_filter(pixels, size=3)
    smoothed = gaussian_filter(clean, 2.5)
    smoothed -= gaussian_filter(smoothed, 20)
    background = np.median(smoothed)
    noise = max(float(np.median(abs(smoothed-background))*1.4826), 1e-6)
    peaks = (smoothed == maximum_filter(smoothed, 17)) & (smoothed > background+3.8*noise)
    peaks[:15] = peaks[-15:] = False
    peaks[:, :15] = peaks[:, -15:] = False
    ys, xs = np.where(peaks)
    order = np.argsort(smoothed[ys, xs])[::-1][:200]
    yy, xx = np.mgrid[-5:6, -5:6]
    stars = []
    for index in order:
        y, x = ys[index], xs[index]
        weights = np.maximum(smoothed[y-5:y+6, x-5:x+6], 0)
        total = weights.sum()
        if total <= 0:
            continue
        dx, dy = (xx*weights).sum()/total, (yy*weights).sum()/total
        stars.append((x+dx+1, y+dy+1, smoothed[y,x]))
    if len(stars) < 8:
        raise HTTPException(422, f"Only {len(stars)} reliable narrowband star candidates; increase exposure or gain and check focus.")
    coordinates = np.asarray(stars)
    fits.BinTableHDU.from_columns([
        fits.Column(name=name, format="D", array=coordinates[:, index])
        for index, name in enumerate(("X", "Y", "FLUX"))
    ]).writeto(destination)
    return width, height, len(stars)


async def solve_path(source, data):
    global active_solver, solver_aborted
    command = shutil.which("solve-field")
    if not command:
        raise HTTPException(503, "Astrometry.net solve-field is not installed")
    if solver_lock.locked():
        raise HTTPException(409, "Plate solver is already running")
    async with solver_lock:
        solver_aborted = False
        with tempfile.TemporaryDirectory(prefix="astroapp-solve-") as directory:
            output = Path(directory) / "solution.wcs"
            solved = Path(directory) / "solved"
            args = [command, "--dir", directory, "--no-plots", "--no-verify",
                    "--new-fits", "none", "--wcs", str(output), "--solved", str(solved),
                    "--cpulimit", str(data.timeout)]
            started = time.monotonic()
            solver_status.update(state="PLATE_SOLVING", started_at=time.time(), timeout=data.timeout, narrowband=data.narrowband, downsample=data.downsample, detail="Extracting stars" if data.narrowband else "Searching star indexes")
            config = os.environ.get("ASTROAPP_SOLVER_CONFIG")
            if config:
                args += ["--config", config]
            if data.coordinates:
                args += ["--ra", str(data.coordinates.ra), "--dec", str(data.coordinates.dec), "--radius", str(data.radius)]
            if data.narrowband:
                source_list = Path(directory) / "stars.xyls"
                width, height, count = await asyncio.to_thread(narrowband_source_list, source, source_list)
                args += ["--width", str(width), "--height", str(height),
                         "--x-column", "X", "--y-column", "Y", "--sort-column", "FLUX"]
                source = source_list
                solver_status["detail"] = f"Searching indexes using {count} filtered star candidates"
            else:
                args += ["--downsample", str(data.downsample)]
            if data.scale:
                low, high = (.73, 1.46) if data.narrowband else (.85, 1.15)
                args += ["--scale-units", "arcsecperpix", "--scale-low", str(data.scale*low),
                         "--scale-high", str(data.scale*high)]
            if solver_aborted:
                raise HTTPException(409, "Plate solve aborted")
            env = dict(os.environ)
            diagnostic_trace.record("solver", "started", timeout=data.timeout, downsample=data.downsample)
            with (Path(directory) / "solver.log").open("wb") as log:
                process = await asyncio.create_subprocess_exec(*args, str(source), stdout=log, stderr=log,
                                                               env=env, start_new_session=True)
                active_solver = process
                if solver_aborted:
                    process.kill()
                try:
                    await asyncio.wait_for(process.wait(), timeout=data.timeout+5)
                except BaseException as exc:
                    import signal
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await process.wait()
                    if isinstance(exc, TimeoutError):
                        raise HTTPException(504, "Plate solver timed out. Verify the active filter, plate-solving gain, and exposure time.") from exc
                    raise
                finally:
                    active_solver = None
            if solver_aborted:
                raise HTTPException(409, "Plate solve aborted")
            if process.returncode or not solved.is_file() or not output.is_file():
                import logging
                log_tail = (Path(directory) / "solver.log").read_text(errors="replace")[-2500:]
                logging.getLogger(__name__).warning("Plate solver failed (narrowband=%s, scale=%s): %s",
                                                   data.narrowband, data.scale, log_tail)
                raise HTTPException(422, "Plate solving failed. Check installed indexes, exposure quality and search constraints.")
            result = await asyncio.to_thread(solution, output, time.monotonic()-started)
            return result



def matched_objects(result, width, height):
    wcs = WCS(fits.Header(result["wcs"])).celestial
    with connection() as db:
        objects = db.execute("""SELECT name,common_name,ra,dec,major_arcmin
                                FROM celestial_objects ORDER BY major_arcmin DESC NULLS LAST,name""").fetchall()
    if not objects:
        return []
    x, y = wcs.world_to_pixel(SkyCoord([row["ra"] for row in objects]*u.deg,
                                       [row["dec"] for row in objects]*u.deg, frame="icrs"))
    matches = []
    seen = set()
    for px, py, row in zip(x, y, objects):
        key = (row["name"], row["ra"], row["dec"])
        if key in seen or not (0 <= px < width and 0 <= py < height):
            continue
        seen.add(key)
        matches.append((float(px), float(py), row))
    return matches


def render_annotation(source, result, color_source=None):
    from PIL import Image, ImageDraw, ImageFont
    from .images import jpeg_preview

    if color_source:
        with Image.open(color_source) as original:
            icc = original.info.get("icc_profile")
            image = original.convert("RGB")
        width, height = image.size
        image.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
    else:
        icc = None
        pixels = fits.getdata(source, memmap=False)
        if pixels.ndim == 3 and pixels.shape[0] in (3, 4):
            pixels = np.moveaxis(pixels[:3], 0, -1)
        height, width = pixels.shape[:2]
        header = fits.getheader(source)
        preview = jpeg_preview(pixels, bayer=header.get("BAYERPAT"), max_adu=header.get("MAXADU"))
        image = Image.open(io.BytesIO(preview)).convert("RGB")

    draw = ImageDraw.Draw(image, "RGBA")
    font_size = max(12, round(min(image.size)*.037))
    font = ImageFont.load_default(size=font_size)
    padding = max(3, font_size//5)
    matches = matched_objects(result, width, height)
    scale = min(result.get("scale_arcsec_per_pixel", [1]))
    occupied = []
    for px, py, row in matches:
        x, y = px*image.width/width, py*image.height/height
        radius = max(font_size*.35, (row["major_arcmin"] or 0)*30/scale*image.width/width)
        radius = min(radius, min(image.size)*.35)
        draw.ellipse((x-radius,y-radius,x+radius,y+radius), outline=(235,246,252,175), width=max(1,font_size//17))
        name = row["name"]
        box_width = draw.textlength(name, font=font)+2*padding
        box_height = font_size+2*padding
        for dy in (-radius-box_height-8, radius+8, -box_height):
            left = max(0,min(image.width-box_width,x-box_width/2))
            top = y+dy
            right, bottom = left+box_width,top+box_height
            if top < 0 or bottom > image.height or any(left<r and right>l and top<b and bottom>t for l,t,r,b in occupied):
                continue
            connector_y = bottom if dy < 0 else top
            marker_y = y + (radius if dy >= 0 else -min(radius, y-connector_y))
            draw.line((max(left,min(right,x)),connector_y,x,marker_y), fill=(235,246,252,185), width=1)
            draw.rectangle((left,top,right,bottom), fill=(8,12,18,200), outline=(218,228,239,140))
            draw.text((left+padding,top+padding), name, fill="white", font=font, anchor="lt")
            occupied.append((left,top,right,bottom))
            break
    output = io.BytesIO()
    image.save(output, format="JPEG", quality=94, subsampling=0, icc_profile=icc)
    objects = [{"id": row["name"], "name": row["common_name"], "ra": row["ra"], "dec": row["dec"]}
               for _, _, row in matches]
    return output.getvalue(), objects


def annotated_image(source, result):
    image, _ = render_annotation(source, result)
    return Response(image, media_type="image/jpeg",
                    headers={"Content-Disposition": 'attachment; filename="astroapp-annotated.jpg"'})


@router.get("/astronomy/solve/{job}/{sequence}/annotated")
def annotate_saved(job: str, sequence: int):
    from .acquisition import saved_fits
    with connection() as db:
        row = db.execute("SELECT result FROM plate_solutions WHERE job_id=? AND sequence=?", (job, sequence)).fetchone()
    if not row:
        raise HTTPException(404, "Solve the image before downloading an annotation")
    return annotated_image(saved_fits(job, sequence), json.loads(row[0]))


upload_lock = asyncio.Lock()
UPLOAD_LIMIT = 128 * 1024**2


def prepare_upload(upload):
    from PIL import Image

    with upload.open("rb") as handle:
        is_fits = handle.read(9).startswith(b"SIMPLE  ")
    source = upload.with_suffix(".fits")
    try:
        if is_fits:
            with fits.open(upload, memmap=True, lazy_load_hdus=True) as hdus:
                header = hdus[0].header
                width, height = header.get("NAXIS1", 0), header.get("NAXIS2", 0)
                if header.get("NAXIS") != 2 or not 0 < width*height <= 40_000_000:
                    raise ValueError("Unsupported image dimensions")
            upload.rename(source)
        else:
            with Image.open(upload, formats=["JPEG", "PNG"]) as image:
                if not 0 < image.width*image.height <= 12_000_000:
                    raise ValueError("Unsupported JPEG or PNG dimensions")
                pixels = np.asarray(image.convert("L"))
                fits.writeto(source, pixels)
    except (OSError, ValueError, TypeError, Image.DecompressionBombError) as exc:
        raise HTTPException(422, "Upload a two-dimensional FITS up to 40 MP, or a JPEG or PNG up to 12 MP") from exc
    return source


@router.post("/astronomy/solve-upload")
async def solve_upload(request: Request, timeout: int = Query(120, ge=10, le=600),
                       downsample: int = Query(2, ge=1, le=8), scale: float | None = Query(None, gt=0, le=120)):
    if upload_lock.locked():
        raise HTTPException(409, "Another plate-solving upload is running")
    if request.headers.get("content-length", "").isdigit() and int(request.headers["content-length"]) > UPLOAD_LIMIT:
        raise HTTPException(413, "The image upload limit is 128 MiB")
    async with upload_lock:
        with tempfile.TemporaryDirectory(prefix="astroapp-upload-") as directory:
            upload = Path(directory)/"upload.bin"
            size = 0
            with upload.open("wb") as output:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > UPLOAD_LIMIT:
                        raise HTTPException(413, "The image upload limit is 128 MiB")
                    output.write(chunk)
            source = await asyncio.to_thread(prepare_upload, upload)
            from .mount_workflows import solve_defaults
            result = await solve_path(source, Solve(job="upload", sequence=1, timeout=timeout, narrowband=solve_defaults().narrowband,
                                                    downsample=downsample, scale=scale))
            color_source = upload if upload.exists() else None
            image, objects = await asyncio.to_thread(render_annotation, source, result, color_source)
            return {"image": base64.b64encode(image).decode("ascii"), "objects": objects, "solution": result}


class PolarSample(Coordinates):
    observed_at: AwareDatetime


class PolarAlignment(BaseModel):
    latitude: float = Field(gt=-89.5, lt=89.5)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(default=0, ge=-500, le=10000)
    samples: list[PolarSample] = Field(min_length=3, max_length=3)


@router.post("/astronomy/polar")
def polar_alignment(data: PolarAlignment):
    """Infer the axis from three directions observed at fixed declination."""
    if abs(data.latitude) < 0.1:
        raise HTTPException(422, "Choose a site at least 0.1° from the equator for automatic pole selection")
    location = EarthLocation.from_geodetic(data.longitude*u.deg, data.latitude*u.deg, data.elevation*u.m)
    times = Time([sample.observed_at for sample in data.samples])
    directions = SkyCoord([sample.ra for sample in data.samples] * u.deg,
                          [sample.dec for sample in data.samples] * u.deg, frame="icrs")
    measured = directions.transform_to(AltAz(obstime=times, location=location))
    p, q, r = measured.cartesian.xyz.value.T
    first, second = q - p, r - q
    cross = np.cross(first, second)
    norm = np.linalg.norm(cross)
    if min(np.linalg.norm(first), np.linalg.norm(second), np.linalg.norm(r-p)) < 0.025 or norm < .001:
        raise HTTPException(422, "Pointings are too close together or degenerate. Use a wider RA rotation.")
    axis = cross / norm
    pole_az = 0 if data.latitude > 0 else 180
    pole_alt = abs(data.latitude)
    alt_rad, az_rad = np.deg2rad([pole_alt, pole_az])
    pole = np.array([np.cos(alt_rad)*np.cos(az_rad), np.cos(alt_rad)*np.sin(az_rad), np.sin(alt_rad)])
    if axis @ pole < 0:
        axis = -axis
    altitude = np.rad2deg(np.arctan2(axis[2], np.hypot(axis[0], axis[1])))
    azimuth = np.rad2deg(np.arctan2(axis[1], axis[0])) % 360
    az_adjustment = (pole_az - azimuth + 180) % 360 - 180
    separation = np.rad2deg(np.arctan2(np.linalg.norm(np.cross(axis, pole)), axis @ pole))
    return {"axis_altitude_deg": float(altitude), "axis_azimuth_deg": float(azimuth),
            "increase_altitude_deg": float(pole_alt-altitude), "clockwise_azimuth_adjustment_deg": float(az_adjustment),
            "total_error_arcmin": float(separation*60)}


def observation_timestamp(metadata):
    stamp = datetime.fromisoformat(json.loads(metadata)["DATE-OBS"])
    if stamp.tzinfo is None:
        stamp=stamp.replace(tzinfo=timezone.utc)
    return stamp.isoformat()


def observation_midpoint(metadata):
    details=json.loads(metadata)
    half=float(details.get("EXPTIME") or 0)/2
    return (datetime.fromisoformat(observation_timestamp(metadata))+timedelta(seconds=half)).isoformat()


@router.get("/astronomy/solutions")
def solutions():
    from .acquisition import archive_query

    with connection() as db:
        return [{"job": row["job_id"], "sequence": row["sequence"], **json.loads(row["result"]),
                 "date_obs": observation_timestamp(row["metadata"]), "midpoint":observation_midpoint(row["metadata"]),
                 "camera":row["camera"],"server_id":row["server_id"]}
                for row in db.execute(f"""SELECT p.*, e.metadata, j.camera, j.server_id {archive_query(db)} JOIN plate_solutions p
                USING(job_id, sequence) JOIN acquisition_jobs j ON j.id=e.job_id WHERE d.job_id IS NULL AND fits_available(s.root,e.fits_path)
                ORDER BY e.created_at DESC LIMIT 200""")]


class SiteLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float | None = Field(default=None, ge=-500, le=10000)


@router.put("/astronomy/location")
def save_location(site: SiteLocation):
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('observatory_location',?)", (site.model_dump_json(),))
    return site


@router.get("/astronomy/location/saved")
def saved_location():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='observatory_location'").fetchone()
    if row is None:
        raise HTTPException(404, "No observatory location has been saved")
    return json.loads(row[0])


@router.get("/astronomy/location")
async def gps_location():
    data = await gps_fix()
    try:
        fix = Visibility.model_validate({"ra":0,"dec":0,"latitude":data.get("lat"),
            "longitude":data.get("lon"), "start":datetime.now(timezone.utc)})
    except ValueError as exc:
        raise HTTPException(503, "No GPS fix available from the local gpsd service") from exc
    altitude = data.get("altMSL") if data.get("mode", 0) >= 3 else None
    return {"latitude":fix.latitude,"longitude":fix.longitude,
            "elevation":altitude if isinstance(altitude,(float,int)) and np.isfinite(altitude) else None}


async def gps_fix():
    """Read one position and time report from a local gpsd receiver."""
    writer = None
    try:
        async with asyncio.timeout(3):
            reader, writer = await asyncio.open_connection("127.0.0.1", 2947)
            writer.write(b'?WATCH={"enable":true,"json":true};\n')
            await writer.drain()
            while line := await reader.readline():
                data = json.loads(line)
                if isinstance(data,dict) and data.get("class") == "TPV" and data.get("mode", 0) >= 2:
                    return data
    except (OSError, ValueError, TimeoutError):
        pass
    finally:
        if writer:
            writer.close()
    raise HTTPException(503, "No GPS fix available from the local gpsd service")


class CacheDirectory(BaseModel):
    folder: str = Field(max_length=4096)


@router.get("/astronomy/cache-folder")
def cache_folder():
    from . import nina_cache
    folder = nina_cache.directory()
    try:
        count=len(nina_cache.tiles_at(folder)) if folder else 0
    except (OSError,ValueError,SyntaxError):
        count=0
    return {"folder":str(folder) if folder else "", "tiles":count}


@router.put("/astronomy/cache-folder")
def set_cache_folder(data: CacheDirectory):
    from . import nina_cache
    value=data.folder.strip()
    if value:
        path=Path(value)
        if not path.is_absolute():
            raise HTTPException(422,"Enter an absolute folder on the Ubuntu server")
        try:
            path=path.resolve(strict=True)
            if not any(path.is_relative_to(root) for root in ("/home","/srv","/var/lib/astroapp","/mnt","/media","/run/media")):
                raise ValueError("Choose a folder in a supported data location")
            if not nina_cache.tiles_at(path):
                raise ValueError("This index has no supported north-up HiPS tiles")
        except (OSError,ValueError,SyntaxError) as exc:
            raise HTTPException(422,f"Unable to use the N.I.N.A. cache: {exc}") from exc
        value=str(path)
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('nina_cache',?)",(value,))
    return cache_folder()


@router.get("/astronomy/survey")
async def survey_image(ra: float = Query(ge=0, lt=360), dec: float = Query(ge=-90, le=90),
                       fov: float = Query(ge=0.05, le=120), offline: bool=False, thumbnail: bool=False,
                       source: Literal["auto","offline","dss"]="auto"):
    import hashlib
    import httpx

    params = {"hips":"CDS/P/DSS2/color","width":768,"height":768,"fov":round(fov,5),
              "ra":round(ra,6),"dec":round(dec,6),"projection":"TAN","coordsys":"icrs","format":"jpg"}
    if source!="dss":
        from . import nina_cache
        local = await asyncio.to_thread(nina_cache.render,ra,dec,fov,192 if thumbnail else 768)
        if local is not None:
            return Response(local,media_type="image/jpeg",headers={"X-AstroApp-Survey":"nina-cache"})
    key = hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest()
    cache = Path(os.environ.get("ASTROAPP_DATA","/var/lib/astroapp")) / "survey-cache"
    cached = cache / f"{key}.jpg"
    try:
        return Response(cached.read_bytes(), media_type="image/jpeg", headers={"X-AstroApp-Survey":"cached"})
    except OSError:
        pass
    if offline or source=="offline":
        raise HTTPException(404,"No local image covers this field")
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
            async with client.stream("GET", "https://alasky.cds.unistra.fr/hips-image-services/hips2fits", params=params) as reply:
                reply.raise_for_status()
                if reply.headers.get("content-type","").split(";")[0] != "image/jpeg":
                    raise ValueError("Unexpected survey image format")
                image = bytearray()
                async for chunk in reply.aiter_bytes():
                    if len(image)+len(chunk)>4*1024**2:
                        raise ValueError("Survey image exceeds limit")
                    image.extend(chunk)
        if not image.startswith(b"\xff\xd8"):
            raise ValueError("Invalid survey JPEG")
        path = None
        try:
            cache.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache,delete=False) as output:
                path = Path(output.name)
                output.write(image)
            path.replace(cached)
        except OSError:
            if path:
                path.unlink(missing_ok=True)
        return Response(bytes(image), media_type="image/jpeg", headers={"X-AstroApp-Survey":"downloaded"})
    except (httpx.HTTPError,ValueError) as exc:
        raise HTTPException(502, "Survey image is not cached and the survey service is unavailable") from exc


@router.get("/astronomy/requirements")
async def requirements():
    from . import local_indi
    import httpx
    from .acquisition import roots

    def check(name, ready, detail):
        return {"name":name,"ready":bool(ready),"detail":detail}

    indexes = set(Path("/usr/share/astrometry").glob("index*.fits"))
    config = Path(os.getenv("ASTROAPP_SOLVER_CONFIG", "/etc/astrometry.cfg"))
    if config.is_file():
        try:
            for line in config.read_text().splitlines():
                parts = line.strip().split(maxsplit=1)
                if len(parts) == 2 and parts[0] == "add_path":
                    indexes.update(Path(parts[1]).glob("index*.fits"))
        except OSError:
            pass
    checks = [
        check("Astrometry.net", shutil.which("solve-field"), "Local plate solver executable"),
        check("Solver indexes", indexes, f"{len(indexes)} available index files"),
        check("Native guiding", True, "Runs within the AstroApp server using local INDI"),
        check("INDI", shutil.which("indiserver"), "Optional Linux hardware driver service"),
        check("GPSD", shutil.which("gpsd"), "Optional server GPS receiver service"),
    ]
    for label, path in zip(("FITS storage","JPEG storage"), roots()):
        directory = path
        while not directory.exists() and directory != directory.parent:
            directory = directory.parent
        writable = os.access(directory, os.W_OK)
        checks.append(check(label, writable, f"{shutil.disk_usage(directory).free/1e9:.2f} GB free"))
    async def inspect_server(row):
        try:
            async with asyncio.timeout(3):
                devices = await local_indi.devices(row["url"])
            counts = {kind:sum(item.get("DeviceType","").lower()==kind.lower() for item in devices)
                      for kind in ("Camera","Telescope","SafetyMonitor")}
            detail = ", ".join(f"{value} {kind}" for kind,value in counts.items())
            return check(row["name"], True, detail)
        except (TimeoutError,ValueError,TypeError,httpx.HTTPError):
            return check(row["name"], False, "INDI management endpoint unreachable")

    with connection() as db:
        servers = db.execute("SELECT name,url FROM servers WHERE url=? ORDER BY id",(local_indi.URL,)).fetchall()
    return checks + (await asyncio.gather(*(inspect_server(row) for row in servers)) if servers else [
        check("INDI",False,"Add a camera and mount endpoint in Devices")])


VISIBLE_TYPES = {
    "nebula": {"Neb", "EmN", "RfN", "DrkN", "PN", "HII", "SNR", "Cl+N"},
    "galaxy": {"G", "GPair", "GTrpl", "GGroup"},
    "cluster": {"OCl", "GCl", "Cl+N", "As*"},
}
FEATURED_MESSIER = (31, 42, 45, 81, 82, 51, 101, 8, 20, 16, 17, 33, 13, 57, 27, 1)


class TargetField(BaseModel):
    width_deg: float = Field(gt=0, le=180)
    height_deg: float = Field(gt=0, le=180)


def target_field_fill(major_arcmin, minor_arcmin, field):
    """Area overlap for a centered ellipse aligned with the frame's long side."""
    if not major_arcmin or not minor_arcmin or min(major_arcmin, minor_arcmin) <= 0:
        return 0.0
    long_field, short_field = sorted((field.width_deg * 60, field.height_deg * 60), reverse=True)
    major, minor = sorted((major_arcmin, minor_arcmin), reverse=True)
    a, b = major / 2, minor / 2
    x = min(a, long_field / 2)
    cap = short_field / 2
    # The integral is flat until the ellipse falls below the frame's short edge.
    flat = min(x, a * math.sqrt(1 - (cap / b)**2)) if cap < b else 0
    def primitive(position):
        ratio = min(1.0, position/a)
        return a*b/2 * (ratio * math.sqrt(1-ratio**2) + math.asin(ratio))
    return min(1.0, 4 * (cap * flat + primitive(x) - primitive(flat)) / (long_field * short_field))


def popularity_key(row):
    from .catalog import IDENTIFIER, designation
    ids = {designation(match)[:2] for match in IDENTIFIER.finditer(f"{row['name']} {row['aliases']}")}
    for rank, messier in enumerate(FEATURED_MESSIER):
        if ("M", messier) in ids:
            return 0, rank
    if any(prefix == "M" for prefix, _ in ids):
        tier = 1
    elif any(prefix == "C" for prefix, _ in ids):
        tier = 2
    else:
        tier = 3 if row["common_name"] else 4
    return tier, row["magnitude"] if row["magnitude"] is not None else math.inf


class VisibleCatalog(BaseModel):
    latitude: float = Field(ge=-90,le=90)
    longitude: float = Field(ge=-180,le=180)
    elevation: float = Field(default=0,ge=-500,le=10000)
    start: AwareDatetime
    min_altitude: float = Field(default=25,ge=0,le=90)
    at: AwareDatetime | None = None
    minimum_hours: float = Field(default=0,ge=0,le=24)
    name: str = Field(default="",max_length=100)
    object_type: Literal["all", "nebula", "galaxy", "cluster"] = "all"
    min_size_arcmin: float | None = Field(default=None, ge=0, le=10800)
    max_size_arcmin: float | None = Field(default=None, ge=0, le=10800)
    field: TargetField | None = None
    minimum_field_fill: float = Field(default=50, ge=0, le=100)
    order: Literal["popularity", "altitude", "hours", "size"] = "popularity"
    limit: int = Field(default=20, ge=1, le=80)
    avoid_full_moon: bool = False
    moon_separation: float = Field(default=60,ge=0,le=180)
    offset: int = Field(default=0,ge=0)


@router.post("/astronomy/visible-targets")
def visible_targets(data: VisibleCatalog):
    from astropy.coordinates import get_body
    from .catalog import object_matches
    with connection() as db:
        db.create_function("object_matches",3,object_matches,deterministic=True)
        objects=db.execute("""SELECT name,aliases,ra,dec,object_type,constellation,magnitude,
                                      major_arcmin,minor_arcmin,common_name
        FROM celestial_objects WHERE ?='' OR object_matches(name,aliases,?) ORDER BY name""",
        (data.name,data.name)).fetchall()
    if data.min_size_arcmin is not None and data.max_size_arcmin is not None and data.min_size_arcmin > data.max_size_arcmin:
        raise HTTPException(422, "Minimum size must be no greater than maximum size")
    filtered = []
    for row in objects:
        if data.object_type != "all" and row["object_type"] not in VISIBLE_TYPES[data.object_type]:
            continue
        size = row["major_arcmin"]
        if data.min_size_arcmin is not None and (size is None or size < data.min_size_arcmin):
            continue
        if data.max_size_arcmin is not None and (size is None or size > data.max_size_arcmin):
            continue
        fill = target_field_fill(size, row["minor_arcmin"], data.field) if data.field else None
        if fill is not None and fill < data.minimum_field_fill / 100:
            continue
        filtered.append({**dict(row), "field_fill": fill})
    objects = filtered
    time=Time(data.start)
    site=EarthLocation.from_geodetic(data.longitude*u.deg,data.latitude*u.deg,data.elevation*u.m)
    current=Time.now()
    moon_time=Time(data.at) if data.at else time
    horizontal=AltAz(obstime=moon_time,location=site)
    moon=get_body("moon",moon_time,location=site).transform_to(horizontal)
    solar=get_sun(moon_time).transform_to(horizontal)
    illumination=(1-np.cos(moon.separation(solar).rad))/2
    times = time + np.arange(49)*.5*u.hour
    twilight=get_sun(times).transform_to(AltAz(obstime=times,location=site)).alt.deg
    output = {"total":0,"moon_illumination":float(illumination),"minimum_altitude":data.min_altitude,
              "start":data.start.isoformat(),"darkness":(twilight<=-18).tolist(),"solar_altitudes":twilight.round(1).tolist()}
    if not objects:
        return {**output,"targets":[]}
    sky=SkyCoord([row["ra"] for row in objects]*u.deg,[row["dec"] for row in objects]*u.deg,frame="icrs")
    altitudes = np.empty((len(objects),len(times)))
    # Chunk the all-sky transform to bound peak memory.
    for first in range(0,len(objects),1000):
        partial=sky[first:first+1000,None].transform_to(AltAz(obstime=times[None,:],location=site))
        altitudes[first:first+1000]=partial.alt.deg
    above=altitudes>=data.min_altitude
    segment=(above[:,:-1]&above[:,1:]).astype(float)
    crossing=above[:,:-1]^above[:,1:]
    first,last=altitudes[:,:-1],altitudes[:,1:]
    with np.errstate(divide="ignore",invalid="ignore"):
        fraction=(data.min_altitude-first)/(last-first)
    segment[crossing]=np.where(above[:,:-1],fraction,1-fraction)[crossing]
    hours=.5*segment.sum(axis=1)
    separation=sky.transform_to(horizontal).separation(moon).deg
    selected_altitude = sky.transform_to(horizontal).alt.deg
    visible=(selected_altitude >= data.min_altitude) & (hours >= data.minimum_hours) & (hours > 0)
    if data.avoid_full_moon and illumination>=.9 and moon.alt.deg>0:
        visible &= separation>=data.moon_separation
    peaks = np.max(altitudes, axis=1)
    sort_key = {
        "popularity": lambda i: (*popularity_key(objects[i]), -hours[i], -peaks[i]),
        "altitude": lambda i: (-peaks[i], -hours[i]),
        "hours": lambda i: (-hours[i], -peaks[i]),
        "size": lambda i: (-(objects[i]["major_arcmin"] or 0), -hours[i]),
    }[data.order]
    ranked=sorted(np.flatnonzero(visible),key=sort_key)
    return {**output,"targets":[{**objects[i],"altitude":float(selected_altitude[i]),"moon_separation":float(separation[i]),
                        "hours_above":float(hours[i]),"altitudes":altitudes[i].round(1).tolist()}
            for i in ranked[data.offset:data.offset+data.limit]],"total":len(ranked)}

