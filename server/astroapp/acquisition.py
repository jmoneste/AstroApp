"""Persistent camera job scheduling and scientific image storage."""
import asyncio
import itertools
import fcntl
import json
import logging
import os
import re
import shutil
import stat
import time
import tempfile
from threading import Event
import uuid
from contextlib import contextmanager, suppress
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from . import flats, automation, local_indi, security, diagnostic_trace, dslr, comets
from .database import connection, database_path
from .camera_defaults import camera_equipment, camera_key
from .refocus import RefocusPolicy, RefocusProgress
from .images import adu_histogram, bayer_at_origin, jpeg_preview, preview_white_balance_enabled, set_preview_white_balance, write_fits_atomic
from . import mount_workflows as motion
from .meridian import MeridianFlip, PointingMismatch, flip_if_due, imaging_pointing, restart_guider, stop_guider, wait_before_initial_pointing

router = APIRouter(prefix="/api", dependencies=[Depends(security.require_session)])
ACTIVE = ("PREPARING", "EXPOSING", "DOWNLOADING")


class Group(BaseModel):
    seconds: float = Field(gt=0, le=86400, allow_inf_nan=False)
    count: int = Field(default=1, ge=1, le=10000)
    gain: int | None = Field(default=None, ge=0)
    offset: int | None = Field(default=None, ge=0)
    binning: int | None = Field(default=None, ge=1, le=16)
    temperature: float | None = Field(default=None, ge=-15, le=30, allow_inf_nan=False)
    delay: float = Field(default=0, ge=0, le=3600, allow_inf_nan=False)
    filter_slot: int | None = Field(default=None, ge=0, le=63)
    auto_flat: bool = False
    matching_dark: int | None = None
    flat_reference: str | None = None
    frame: Literal["Light", "Dark", "Flat", "Bias", "Dark flat"] = "Light"


class CompletionTasks(BaseModel):
    mount: Literal["none", "home", "park"] = "none"
    disconnect: bool = False
    cooler_off: bool = False
    shutdown: bool = False

    @property
    def enabled(self):
        return self.mount != "none" or self.disconnect or self.cooler_off or self.shutdown


class PreTasks(BaseModel):
    guide_camera: int | None = Field(default=None, ge=1)
    guide_mount: int | None = Field(default=None, ge=1)
    guide_profile: int | None = Field(default=None, ge=1)
    cooler_on: bool = False
    center: bool = True
    dither_every: int = Field(default=0, ge=0, le=1000)
    dither_pixels: float = Field(default=2, gt=0, le=15)


async def plan_guider(mount, guide_camera, selected=None):
    from .guiding import profile_for
    try:
        return profile_for(guide_camera,mount,selected)
    except ValueError as exc:
        raise ValueError(f"Guiding is not configured for this plan. {exc}") from exc


class Plan(BaseModel):
    server_id: int = Field(ge=1)
    camera: int = Field(ge=0)
    target: str = Field(min_length=1, max_length=100)
    groups: list[Group] = Field(min_length=1, max_length=64)
    start: AwareDatetime | None = None
    acknowledge_unmonitored_schedule: bool = False
    acknowledge_manual_pointing: bool = False
    mount: motion.MountConfig | None = None
    pointings: list[motion.Pointing] = Field(default_factory=list, max_length=225)
    polar: motion.PolarConfig | None = None
    preview: bool = False
    preview_loop: bool = False
    solve_preview: bool = False
    sky_angle: float | None = Field(default=None,ge=0,lt=360)
    rotator: int | None = Field(default=None,ge=1)
    cohort: str | None = None
    cohort_size: int = Field(1, ge=1, le=3)
    after_completion: CompletionTasks = Field(default_factory=CompletionTasks)
    meridian_flip: MeridianFlip | None = None
    pre_tasks: PreTasks = Field(default_factory=PreTasks)
    comet: comets.CometTracking | None = None
    workspace: Literal["planner", "autorun", "comet"] | None = None
    optical_multiplier: float = Field(default=1, gt=0, le=20)
    telescope_id: int | None = Field(default=None, ge=1)
    filterwheel: int | None = Field(default=None, ge=1)
    refocus: RefocusPolicy | None = None
    focus_group: bool = False
    focus_owner: int | None = None
    focus_focuser: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_motion(self):
        if self.comet and (not self.mount or len(self.pointings)!=1 or self.polar or self.meridian_flip or
                           any(group.frame!="Light" or group.seconds>1800 for group in self.groups)):
            raise ValueError("Comet imaging requires one pointing, a mount, and Light exposures of 30 minutes or less")
        if self.preview_loop and not self.preview:
            raise ValueError("Loop is only available for preview")
        if self.preview and (self.mount or self.start or len(self.groups)!=1 or self.groups[0].count!=1):
            raise ValueError("Preview takes one immediate exposure per camera")
        if bool(self.mount) != bool(self.pointings or self.polar):
            raise ValueError("Mount workflows require a mount and at least one pointing or polar alignment")
        if self.polar and (self.pointings or self.start or self.polar.direction not in (-1,1) or abs(self.mount.latitude)<.1):
            raise ValueError("Polar alignment requires an immediate RA-only sweep at a site above 0.1° absolute latitude")
        if not self.pre_tasks.center and len(self.pointings) > 1:
            raise ValueError("GoTo and center is required for a mosaic with multiple panels")
        if self.pre_tasks.guide_camera is not None and ((not self.mount and not self.pre_tasks.guide_mount) or self.pre_tasks.guide_camera == self.camera or self.preview or self.polar):
            raise ValueError("Select a separate guide camera and assigned mount in Device Management")
        if self.meridian_flip and (not self.mount or not self.pointings or self.polar or self.preview):
            raise ValueError("Meridian flip requires an imaging plan with a mount and target")
        if self.after_completion.enabled and (not self.mount or self.polar or self.preview):
            raise ValueError("After completion tasks require an imaging plan with a mount")
        if any(group.filter_slot is not None for group in self.groups) and self.filterwheel is None:
            raise ValueError("Assign the filter wheel in Device Management")
        if self.refocus and (self.polar or not any(group.frame=="Light" for group in self.groups)):
            raise ValueError("Automatic refocus needs light exposures")
        return self


class Cancelled(Exception):
    pass


def default_roots():
    data = Path(os.environ.get("ASTROAPP_DATA", "/var/lib/astroapp"))
    return (Path(os.environ.get("ASTROAPP_IMAGES", data / "images")).resolve(),
            Path(os.environ.get("ASTROAPP_PREVIEWS", data / "previews")).resolve())


def roots():
    image, preview = default_roots()
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='image_root'").fetchone()
    return (Path(row[0]) if row else image, preview)


def archive_path(root, relative):
    root = Path(root)
    path = (root / relative).resolve()
    return path if path.is_relative_to(root) else None


def fits_available(root, relative):
    path = archive_path(root or default_roots()[0], relative)
    return bool(path and path.is_file())


def archive_query(db):
    db.create_function("fits_available", 2, fits_available)
    return """FROM exposure_records e LEFT JOIN exposure_storage s USING(job_id, sequence)
              LEFT JOIN deleted_images d USING(job_id, sequence)"""


def saved_fits(job, sequence):
    with connection() as db:
        row = db.execute(f"""SELECT e.fits_path, s.root {archive_query(db)}
                             WHERE d.job_id IS NULL AND e.job_id=? AND e.sequence=?""",
                         (job, sequence)).fetchone()
    if row:
        path = archive_path(row["root"] or default_roots()[0], row["fits_path"])
        if path and path.is_file():
            return path
    raise HTTPException(404, "Saved FITS file is unavailable")


def mounted_storage():
    mounts = []
    bases = [Path("/media"), Path("/mnt"), Path("/run/media")]
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        parts = line.split()
        target = Path(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), parts[4]))
        source = parts[parts.index("-") + 2]
        if source.startswith("/dev/") and not source.startswith("/dev/loop") and any(target.is_relative_to(base) for base in bases):
            block = Path("/sys/dev/block", parts[2]).resolve()
            usb = any(re.fullmatch(r"usb[0-9]+", part) for part in block.parts)
            mounts.append({"id": f"{parts[0]}:{target}", "usb": usb, "filesystem": parts[parts.index("-")+1],
                           "path": str(target), "writable": "rw" in parts[5].split(",")})
    return mounts


@router.get("/storage")
def storage():
    return {"root": str(roots()[0]), "mounts": mounted_storage()}


class UsbMove(BaseModel):
    mount_id: str = Field(max_length=4096)
    calibration_only: bool = False


class UsbTransferCancelled(Exception):
    pass


def check_usb_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise UsbTransferCancelled


def usb_destination(mount_id):
    mount = next((item for item in mounted_storage() if item["usb"] and item["id"] == mount_id), None)
    if not mount:
        raise HTTPException(409, "The selected USB drive is unavailable")
    if not mount.get("writable", True):
        raise HTTPException(409, "The USB drive is mounted read-only")
    target = Path(mount["path"])
    if not os.access(target, os.W_OK | os.X_OK):
        target /= "Astro Exports"
    if target.is_symlink() or not os.access(target, os.W_OK | os.X_OK):
        raise HTTPException(409, "The AstroApp service needs write access to the USB drive or its Astro Exports folder.")
    return mount, target


def move_images_to_usb(data, progress, cancel=None):
    mount, target = usb_destination(data.mount_id)
    moved, errors = 0, []
    with connection() as db:
        rows = db.execute(f"""SELECT e.job_id,e.sequence,e.fits_path,s.root
            {archive_query(db)} WHERE d.job_id IS NULL AND
            (NOT ? OR json_extract(e.metadata,'$.IMAGETYP') IN ('Flat','Dark','Dark flat','Bias'))""",
            (data.calibration_only,)).fetchall()
    files = []
    for row in rows:
        check_usb_cancel(cancel)
        source = archive_path(row["root"] or default_roots()[0], row["fits_path"])
        usb_relative = portable_path(row["fits_path"], mount.get("filesystem"))
        destination = archive_path(target, usb_relative)
        if not source or not source.is_file() or not destination or source == destination:
            continue
        if destination.exists():
            errors.append(f"{source.name}: destination already exists")
            continue
        if usb_relative != Path(row["fits_path"]):
            with connection() as db:
                if db.execute("SELECT 1 FROM exposure_records WHERE fits_path=?", (str(usb_relative),)).fetchone():
                    errors.append(f"{source.name}: the USB filename conflicts with another recorded capture")
                    continue
        try:
            files.append((row, source, destination, source.stat().st_size))
        except OSError as exc:
            errors.append(f"{source.name}: {exc.strerror or exc}")
    total = sum(size for _, _, _, size in files)
    progress.update(total_bytes=total, total_files=len(files))
    volume = os.statvfs(target)
    block = volume.f_frsize
    needed = sum((size + block - 1) // block * block for _, _, _, size in files)
    if needed > volume.f_bavail * block:
        raise HTTPException(409, f"Not enough space on the USB drive. Need {needed / 1e9:.2f} GB; "
                                 f"{volume.f_bavail * block / 1e9:.2f} GB available.")
    for row, source, destination, size in files:
        check_usb_cancel(cancel)
        try:
            # A staging file under the verified mount makes publication atomic.
            if not any(item["id"] == data.mount_id for item in mounted_storage()):
                raise OSError("USB drive was removed")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".astroapp-", delete=False) as staged:
                temporary = Path(staged.name)
                try:
                    with source.open("rb") as capture:
                        while chunk := capture.read(4 * 1024**2):
                            check_usb_cancel(cancel)
                            staged.write(chunk)
                            progress["bytes_copied"] += len(chunk)
                    staged.flush()
                    os.fsync(staged.fileno())
                    if staged.tell() != size or source.stat().st_size != size:
                        raise OSError("USB copy has an unexpected file size")
                    if not any(item["id"] == data.mount_id for item in mounted_storage()):
                        raise OSError("USB drive was removed")
                    check_usb_cancel(cancel)
                    with destination.open("xb"):
                        pass
                    try:
                        os.chmod(temporary, 0o666)
                        temporary.replace(destination)
                        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
                        try:
                            os.fsync(directory)
                        finally:
                            os.close(directory)
                    except BaseException:
                        destination.unlink(missing_ok=True)
                        raise
                    with connection() as db:
                        db.execute("INSERT OR REPLACE INTO exposure_storage VALUES(?,?,?)",
                                   (row["job_id"],row["sequence"],str(target)))
                        db.execute("UPDATE exposure_records SET fits_path=? WHERE job_id=? AND sequence=?",
                                   (str(destination.relative_to(target)), row["job_id"], row["sequence"]))
                    source.unlink()
                    moved += 1
                    progress["moved"] = moved
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError as exc:
            errors.append(f"{source.name}: {exc.strerror or exc}")
    return errors


usb_transfer = {}
usb_task = None
usb_cancel = None


@router.get("/acquisition/usb-export")
async def usb_export_progress():
    result = dict(usb_transfer)
    if result.get("state") == "moving" and result["bytes_copied"] > 0:
        elapsed = time.monotonic() - result["started"]
        result["remaining_seconds"] = max(0, round(elapsed *
            (result["total_bytes"] - result["bytes_copied"]) / result["bytes_copied"]))
    result.pop("started", None)
    return result


@router.post("/acquisition/usb-export", status_code=202)
async def usb_export(data: UsbMove):
    return await start_usb_export(data, move_images_to_usb)


async def start_usb_export(data, worker):
    global usb_task, usb_cancel
    if coordinator.controls.locked() or coordinator.active or coordinator.previews:
        raise HTTPException(409, "Finish the active acquisition or storage operation first")
    if usb_task and not usb_task.done():
        raise HTTPException(409, "A USB transfer is already in progress")
    usb_transfer.clear()
    usb_transfer.update(state="moving", action=getattr(data, "action", "move"), mount_id=data.mount_id, started=time.monotonic(),
                        total_files=0, total_bytes=0, bytes_copied=0, moved=0, errors=[])
    usb_cancel = Event()
    usb_task = asyncio.create_task(run_usb_export(data, worker, usb_cancel))
    return await usb_export_progress()


@router.post("/acquisition/usb-export/cancel")
async def cancel_usb_export():
    if usb_task is None or usb_task.done() or usb_cancel is None:
        return await usb_export_progress()
    usb_transfer["state"] = "cancelling"
    usb_cancel.set()
    return await usb_export_progress()


async def run_usb_export(data, worker, cancel):
    async with coordinator.controls:
        try:
            check_usb_cancel(cancel)
            errors = await asyncio.to_thread(worker, data, usb_transfer, cancel)
            usb_transfer.update(state="cancelled" if cancel.is_set() else "finished", errors=errors)
        except UsbTransferCancelled:
            usb_transfer.update(state="cancelled")
        except Exception as exc:
            message = str(exc.detail) if isinstance(exc, HTTPException) else str(exc)
            usb_transfer.update(state="failed", errors=[message])


@router.post("/acquisition/usb-eject")
async def usb_eject(data: UsbMove):
    if usb_transfer.get("state") in {"moving", "cancelling"} or coordinator.controls.locked() or coordinator.active or coordinator.previews:
        raise HTTPException(409, "Finish the active transfer or acquisition before ejecting")
    async with coordinator.controls:
        mount = next((item for item in mounted_storage() if item["usb"] and item["id"] == data.mount_id), None)
        if not mount:
            raise HTTPException(409, "The selected USB drive is unavailable")
        if any(root.is_relative_to(Path(mount["path"])) for root in roots()):
            raise HTTPException(409, "Select a different image storage folder before ejecting this drive")
        proc = await asyncio.create_subprocess_exec("/usr/bin/sudo", "-n", "/usr/local/libexec/astroapp-usb-eject",
                                                    stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, error = await proc.communicate((data.mount_id + "\n").encode())
        if proc.returncode:
            raise HTTPException(409, error.decode(errors="replace").strip() or "USB drive could not be unmounted")
        return {"message": "USB drive unmounted. It is safe to remove."}


class StorageSelection(BaseModel):
    root: str = Field(min_length=1, max_length=4096)


@router.put("/storage")
async def select_storage(data: StorageSelection):
    path = Path(data.root)
    if not path.is_absolute() or any(char in data.root for char in ("\n", "\r", "\x00")):
        raise HTTPException(422, "Enter an absolute folder path on the Ubuntu server")
    path = path.resolve()
    permitted = [default_roots()[0], Path("/srv"), Path("/mnt"), Path("/media"), Path("/run/media"), Path("/home")]
    if not any(path.is_relative_to(base) for base in permitted):
        raise HTTPException(422, "Choose the configured image folder or a storage directory under /srv, /mnt, /media, /run/media or /home")
    async with coordinator.controls:
        if coordinator.active:
            raise HTTPException(409, "Wait until acquisition has stopped to change storage")
        helper = os.environ.get("ASTROAPP_STORAGE_HELPER")
        if helper:
            child = await asyncio.create_subprocess_exec(
                "/usr/bin/sudo", "-n", helper, stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                output, error = await asyncio.wait_for(child.communicate((str(path)+"\n").encode()), 15)
            except TimeoutError as exc:
                child.kill()
                await child.wait()
                raise HTTPException(504, "Storage setup timed out") from exc
            if child.returncode:
                raise HTTPException(422, error.decode(errors="replace").strip() or "Storage setup failed")
            path = Path(output.decode().strip())
        if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
            raise HTTPException(422, "The folder must exist and allow the astroapp service to write to it")
        with connection() as db:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('image_root', ?)", (str(path),))
            mount = next((item["path"] for item in sorted(mounted_storage(), key=lambda item: -len(item["path"]))
                          if path.is_relative_to(item["path"])), "")
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('image_mount', ?)", (mount,))
    return storage()


def check_storage_mount():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='image_mount'").fetchone()
    if row and row[0] and not Path(row[0]).is_mount():
        raise ValueError("The selected capture drive is no longer mounted")


def snapshot():
    with connection() as db:
        return [dict(row) for row in db.execute("""
            SELECT j.id, j.target, j.state, j.detail, j.scheduled_at, j.exposure_ends, j.camera, j.server_id,
                   (SELECT COUNT(*) FROM exposure_records e WHERE e.job_id=j.id) AS completed, j.plan,
                   (SELECT MAX(completed_at) FROM acquisition_meridian_flips f WHERE f.job_id=j.id) AS meridian_completed_at,
                   EXISTS(SELECT 1 FROM exposure_records e WHERE e.job_id=j.id AND json_extract(e.metadata,'$.MERFLIP')=1) AS meridian_previously_completed
            FROM acquisition_jobs j WHERE NOT EXISTS (SELECT 1 FROM hidden_acquisition_activity h WHERE h.job_id=j.id) ORDER BY created_at DESC LIMIT 100
        """)]


meridian_progress = {}
polar_counts = {}
preview_counts = {}

def status():
    jobs = []
    for row in snapshot():
        plan = json.loads(row.pop("plan"))
        total = 3 if plan.get("polar") else sum(group["count"] for group in plan["groups"])*max(1,len(plan.get("pointings",[])))
        if plan.get("polar"):
            row["completed"] = polar_counts.get(row["id"], 0)
        if plan.get("polar") and row["state"]=="COMPLETED":
            row["completed"]=3
        row["parallel"] = bool(plan.get("cohort"))
        if plan.get("preview") and row["state"]=="COMPLETED":
            row["completed"]=1
        row["mode"] = "preview" if plan.get("preview") else "polar" if plan.get("polar") else "pointing" if plan.get("mount") else "camera"
        if plan.get("preview_loop"):
            row["completed"] = preview_counts.get(row["id"], 0)
            total = max(1,row["completed"]+1)
        current = meridian_progress.get(row["id"])
        completed_at = row.pop("meridian_completed_at")
        previously_completed = row.pop("meridian_previously_completed")
        if not current and (completed_at is not None or previously_completed):
            current = {"phase": "completed", "completed_at": completed_at}
        jobs.append({**row,"total":total,"workspace":plan.get("workspace"),"meridian":current})
    return jobs


def state(job, name, detail=None, ends=None):
    diagnostic_trace.record("acquisition", "state", job=job, state=name)
    with connection() as db:
        db.execute("UPDATE acquisition_jobs SET state=?, detail=?, exposure_ends=? WHERE id=?",
                   (name, detail, ends, job))
    automation.job_finished(job, name, detail)


def server_url(server):
    with connection() as db:
        row = db.execute("SELECT url FROM servers WHERE id=?", (server,)).fetchone()
    if row is None:
        raise HTTPException(404, "INDI server not found")
    if row[0] != local_indi.URL:
        raise HTTPException(410,"Select the local INDI equipment service")
    return row[0]


async def camera_identity(url, number):
    devices = await local_indi.devices(url)
    for item in devices:
        if item["DeviceType"].lower() == "camera" and item["DeviceNumber"] == number:
            if not item.get("UniqueID"):
                raise ValueError("Camera must have a stable INDI UniqueID")
            return item["UniqueID"].lower()
    raise ValueError("Camera is no longer listed by this INDI server")


def telescope_metadata(telescope_id, multiplier=1):
    if telescope_id is None:
        return {}
    with connection() as db:
        row = db.execute("SELECT manufacturer,model,properties FROM equipment WHERE id=? AND category IN ('Telescope','Camera lens')",
                         (telescope_id,)).fetchone()
    if row is None:
        return {}
    optics = json.loads(row["properties"])
    metadata = {"TELESCOP": f"{row['manufacturer']} {row['model']}".strip().encode("ascii", "replace").decode()}
    for field, key in (("FOCALLEN", "focal_length_mm"), ("APTDIA", "aperture_mm")):
        value = optics.get(key)
        if isinstance(value, (int, float)) and value > 0:
            metadata[field] = value * multiplier if field == "FOCALLEN" else value
    return metadata


class Camera:
    def __init__(self, url, number):
        self.url = url
        self.number = number
        self.base = f"/devices/camera/{number}/"

    async def read(self, member, optional=False):
        try:
            return await local_indi.get(self.url, self.base + member)
        except local_indi.Unsupported:
            if optional:
                return None
            raise

    async def write(self, member, **parameters):
        if member == "setccdtemperature" and not -15 <= parameters["SetCCDTemperature"] <= 30:
            raise ValueError("The cooling setpoint must be between -15 and 30 °C")
        await local_indi.put(self.url, self.base + member, **parameters)
        if member == "setccdtemperature":
            self.save_setpoint(parameters["SetCCDTemperature"])

    def save_setpoint(self, temperature):
        with connection() as db:
            db.execute("""INSERT INTO camera_cooling_settings(camera_id,setpoint)
                          SELECT id,? FROM indi_devices WHERE id=? AND kind='camera'
                          ON CONFLICT(camera_id) DO UPDATE SET setpoint=excluded.setpoint""",
                       (temperature, self.number))

    def saved_setpoint(self):
        with connection() as db:
            row = db.execute("SELECT setpoint FROM camera_cooling_settings WHERE camera_id=?", (self.number,)).fetchone()
        return max(-15, row[0]) if row else None


async def restore_camera_setpoint(url, number, enabled=None):
    camera = Camera(url, number)
    target = camera.saved_setpoint()
    if target is None or not await camera.read("cansetccdtemperature", optional=True):
        return
    if enabled is None:
        with connection() as db:
            row = db.execute("SELECT value FROM app_metadata WHERE key=?", (f"cooler_enabled:{number}",)).fetchone()
        enabled = row[0] != "0" if row else True
    if enabled is not False:
        if enabled and await camera.read("canswitchcooler", optional=True) and await camera.read("cooleron", optional=True) is not True:
            await camera.write("cooleron", CoolerOn=True)
        await camera.write("setccdtemperature", SetCCDTemperature=target)


@router.get("/acquisition/centering-settings")
def centering_settings():
    return motion.solve_defaults()


@router.put("/acquisition/centering-settings")
def save_centering_settings(settings: motion.SolveDefaults):
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('centering_solve_defaults',?)",
                   (settings.model_dump_json(),))
    return settings


class FilenameOptions(BaseModel):
    bin: bool = True
    exposure: bool = False
    temperature: bool = True
    gain: bool = False
    filter: bool = False
    manual_filter: str = Field(default="", max_length=20, pattern=r"^[^\x00-\x1f\x7f]*$")


@router.get("/storage/filenames")
def filename_options():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='filename_options'").fetchone()
    return FilenameOptions.model_validate_json(row[0]) if row else FilenameOptions()


@router.put("/storage/filenames")
async def save_filename_options(options: FilenameOptions):
    async with coordinator.controls:
        if coordinator.active:
            raise HTTPException(409, "Wait for acquisition to finish before changing filenames")
        with connection() as db:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('filename_options',?)", (options.model_dump_json(),))
    return options


def portable_path(relative, filesystem):
    if filesystem in {"vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "msdos"}:
        return Path(*(name.replace(":", "-") for name in Path(relative).parts))
    return Path(relative)


def frame_path(target, camera, group, stamp, index, options, metadata):
    def component(value):
        return re.sub(r"[^A-Za-z0-9+.-]+", "-", str(value)).strip(".-")[:65] or "Unknown"

    def value(number):
        return "Unknown" if number is None else f"{number:g}"

    target,camera,frame=map(component,(target,camera,group.frame))
    xbin = metadata.get("XBINNING", group.binning)
    ybin = metadata.get("YBINNING", xbin)
    parts = [camera, target]
    if options.bin:
        parts.append("Bin" + value(xbin) + ("x" + value(ybin) if xbin != ybin else ""))
    if options.exposure:
        parts.append(f"{group.seconds:g}s")
    if options.temperature:
        parts.append(value(metadata.get("SET-TEMP", metadata.get("CCD-TEMP"))) + "C")
    parts.append(stamp.strftime("%Y-%m-%d_%H:%M:%S"))
    if options.filter and metadata.get("FILTER"):
        parts.append(component(metadata["FILTER"]))
    if options.gain:
        parts.append("Gain" + value(metadata.get("GAIN", group.gain)))
    parts.append(f"{index:05d}.fits")
    return Path(target) / stamp.strftime("%Y-%m-%d") / frame / "_".join(parts)


@contextmanager
def capture_parent(root, relative, *, shared, create=True):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(root, flags)
    access = 0o777 if shared else 0o770
    try:
        for name in relative.parts:
            if create:
                try:
                    os.mkdir(name, access, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_mode & access != access:
                if info.st_uid == os.geteuid():
                    os.fchmod(fd, stat.S_IMODE(info.st_mode) | access)
                if os.fstat(fd).st_mode & access != access:
                    raise ValueError("A capture subfolder does not allow equipment users to manage files")
        yield fd
    finally:
        os.close(fd)


def store_frame(relative, pixels, metadata, image_root, *, check_archive=False):
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Capture path escapes the selected image root")
    fits_pixels = pixels.transpose(2, 0, 1) if pixels.ndim == 3 else pixels
    shared = image_root.name == "Astro Captures"
    if not shared:
        image_root.mkdir(parents=True, exist_ok=True)
    # Publish atomically with the final mode already applied. Walk directory
    # descriptors so a user-writable capture folder cannot redirect the write.
    with capture_parent(image_root, relative.parent, shared=shared) as fd:
        for attempt in range(10000):
            try:
                destination = Path(f"/proc/self/fd/{fd}") / relative.name
                if check_archive:
                    with connection() as db:
                        taken = db.execute("SELECT 1 FROM exposure_records WHERE fits_path=?", (str(relative),)).fetchone()
                    if taken:
                        raise FileExistsError(relative)
                if destination.exists():
                    raise FileExistsError(relative)
                write_fits_atomic(destination, fits_pixels, metadata,
                                  mode=0o666 if shared else 0o660)
                return relative
            except FileExistsError:
                if not attempt:
                    prefix, sequence = relative.stem.rsplit("_", 1)
                    sequence = int(sequence)
                relative = relative.with_name(f"{prefix}_{sequence + attempt + 1:05d}.fits")
        raise ValueError("Could not allocate a unique capture filename")


def repair_capture_permissions():
    """Restore access for existing recorded captures without following links."""
    with connection() as db:
        records = db.execute("""SELECT e.fits_path, s.root FROM exposure_records e
                               LEFT JOIN exposure_storage s USING(job_id, sequence)
                               LEFT JOIN deleted_images d USING(job_id, sequence)
                               WHERE d.job_id IS NULL""").fetchall()

    result = {"repaired": 0, "missing": 0, "errors": []}
    for row in records:
        root = Path(row["root"]) if row["root"] else default_roots()[0]
        relative = Path(row["fits_path"])
        if relative.is_absolute() or ".." in relative.parts:
            result["errors"].append(f"Invalid capture path: {relative}")
            continue
        shared = root.name == "Astro Captures"
        try:
            with capture_parent(root, relative.parent, shared=shared, create=False) as parent:
                fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                try:
                    info = os.fstat(fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
                        raise ValueError("Capture is not a regular, singly linked AstroApp-owned file")
                    access = 0o666 if shared else 0o660
                    if info.st_mode & access != access:
                        os.fchmod(fd, stat.S_IMODE(info.st_mode) | access)
                        result["repaired"] += 1
                finally:
                    os.close(fd)
        except FileNotFoundError:
            result["missing"] += 1
        except (OSError, ValueError) as exc:
            result["errors"].append(f"{root / relative}: {exc}")
    return result


def store_preview(relative, pixels, bayer, max_adu, white_balance=False, frame_type="Light"):
    _, preview_root = roots()
    path = preview_root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    try:
        temp.write_bytes(jpeg_preview(
            pixels, max_width=int(os.getenv("ASTROAPP_JPEG_WIDTH","1920")),
            max_height=int(os.getenv("ASTROAPP_JPEG_HEIGHT","1080")),
            quality=int(os.getenv("ASTROAPP_JPEG_QUALITY","85")), bayer=bayer, max_adu=max_adu, white_balance=white_balance, flat=frame_type=="Flat"
        ))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


POWEROFF_COMMAND = ("/usr/bin/systemctl", "--no-block", "poweroff")


async def poweroff_service(*, verify=False, action: Literal["poweroff", "reboot"] = "poweroff"):
    command = POWEROFF_COMMAND if action == "poweroff" else ("/usr/bin/systemctl", "--no-block", "reboot")
    args = ("-l",) if verify else ()
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/sudo", "-n", *args, "--", *command,
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(process.wait(), 10)
    except TimeoutError:
        with suppress(ProcessLookupError):
            process.kill()
        await process.wait()
        raise ValueError("Server power command timed out") from None
    if code:
        raise ValueError("Server power command permission is unavailable" if verify else "The server refused the power command")


async def park_mount(url, base, stop=None):
    if await local_indi.get(url, base + "atpark") is not True:
        await local_indi.put(url, base + "park")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        if stop is not None and stop.is_set():
            raise Cancelled("Parking cancelled")
        if (await local_indi.get(url, base + "atpark") is True and
            await local_indi.get(url, base + "slewing") is False and
            await local_indi.get(url, base + "parkbusy") is False):
            return
        await asyncio.sleep(.5)
    raise ValueError("Mount did not confirm parking")


async def finish_plan(tasks, mount, camera, stop, update):
    completed = []
    if stop.is_set():
        raise Cancelled("Acquisition cancelled")
    if tasks.mount != "none" or tasks.disconnect:
        await stop_guider(stop)
    if tasks.mount != "none":
        update("FINISHING", "Sending mount home" if tasks.mount == "home" else "Parking mount")
        if await mount.read("connected") is not True or await mount.read("slewing") is not False:
            raise ValueError("Connect the mount and wait for it to stop before finishing the plan")
        try:
            if tasks.mount == "home":
                if await mount.read("canpark") and await mount.read("atpark"):
                    raise ValueError("The mount is parked and cannot go home")
                await local_indi.put(mount.url, mount.path + "gohome", Stop=stop)
                completed.append("Mount reached home")
            else:
                await park_mount(mount.url, mount.path, stop)
                completed.append("Mount parked")
        except (Cancelled, ValueError):
            with suppress(ValueError):
                await local_indi.put(mount.url, mount.path + "abortslew")
            if stop.is_set():
                raise Cancelled("Mount completion task cancelled") from None
            raise
    if stop.is_set():
        raise Cancelled("Acquisition cancelled")
    if tasks.cooler_off:
        update("FINISHING", "Turning off the camera cooler")
        if await camera.read("canswitchcooler", optional=True):
            await camera.write("cooleron", CoolerOn=False)
            completed.append("Camera cooler off")
        else:
            completed.append("Camera has no controllable cooler")
    if stop.is_set():
        raise Cancelled("Acquisition cancelled")
    if tasks.disconnect:
        update("FINISHING", "Disconnecting equipment")
        result = await local_indi.disconnect_devices(camera.url)
        if result["errors"]:
            errors = " · ".join(f"{name}: {reason}" for name, reason in result["errors"].items())
            raise ValueError("Equipment disconnection failed: " + errors)
        completed.append(f"{result['disconnected']} devices disconnected")
    return completed


async def prepare_filter(url, wheel, target, stop):
    base = f"/devices/filterwheel/{wheel}/"
    if not await local_indi.get(url,base+"connected"):
        raise ValueError("Connect the assigned filter wheel")
    names = await local_indi.get(url,base+"names")
    if target is not None and not 0<=target<len(names):
        raise ValueError("The planned filter slot is unavailable")
    position = await local_indi.get(url,base+"position")
    original = position
    if target is not None and position != target:
        if position < 0:
            raise ValueError("The filter wheel is already moving")
        await local_indi.put(url,base+"position",Position=target)
    deadline = time.monotonic()+45
    while position<0 or target is not None and position!=target:
        motion.ensure_not_cancelled(stop)
        if time.monotonic()>=deadline:
            raise ValueError("The filter wheel did not reach the requested slot")
        await asyncio.sleep(.25)
        position = await local_indi.get(url,base+"position")
    if not isinstance(position,int) or not 0<=position<len(names):
        raise ValueError("The filter wheel returned an invalid slot")
    return position,names[position],original


async def apply_filter_offset(url, wheel, previous, slot, focuser, limit, stop):
    """Move the focuser by the difference between two saved filter offsets."""
    from .focus import FocusDevice
    offsets = await local_indi.get(url, f"/devices/filterwheel/{wheel}/focusoffsets")
    if not 0 <= previous < len(offsets) or not 0 <= slot < len(offsets):
        return 0
    steps = offsets[slot]-offsets[previous]
    if steps:
        device = FocusDevice(url, focuser, limit)
        await device.move(await device.initialize()+steps, stop)
    return steps


def assigned_focuser():
    with connection() as db:
        row = db.execute("""SELECT configuration FROM rig_profiles WHERE id=
                            (SELECT value FROM app_metadata WHERE key='active_rig_profile')""").fetchone()
    return json.loads(row[0]).get("slots", {}).get("eaf") if row else None


class Coordinator:
    def __init__(self):
        self.active = {}
        self.previews = set()
        self.quick_frames = {}
        self.controls = asyncio.Lock()
        self.pausing = set()
        self.cover_requests = {}
        self.mount_job = None
        self.video_cameras = set()
        self.video_filterwheel = None
        self.manual_slew = None
        self.manual_hold = None
        self.capture_barriers = {}
        self.guide_start = asyncio.Lock()
        self.plan_guiding = {}
        self.preview_focus = {}
        self.cohorts = {}
        self.pending_accessories = set()
        self.manual_focus_moves = {}
        self.powering_off = False
        self.cloud_home_pending = False
        self.cloud_warning = ""

    def request_cloud_home(self, number, session, warning):
        if self.cloud_home_pending:
            return
        self.cloud_home_pending = True
        self.cloud_warning = warning
        action = "home"
        # Prevent another queued plan from moving the mount after it goes home.
        with connection() as db:
            for ident, (_, _, stop, _) in self.active.items():
                row = db.execute("SELECT plan FROM acquisition_jobs WHERE id=?", (ident,)).fetchone()
                if row:
                    plan = json.loads(row["plan"])
                    mount = (plan.get("mount") or {}).get("number", plan.get("pre_tasks", {}).get("guide_mount"))
                    if mount == number and plan.get("after_completion", {}).get("mount") == "park":
                        action = "park"
                stop.set()
            db.execute("""UPDATE acquisition_jobs SET state='PAUSED',detail=?
                          WHERE state='SCHEDULED' AND
                          (json_extract(plan,'$.mount.number')=? OR
                           json_extract(plan,'$.pre_tasks.guide_mount')=?)""",
                       (warning, number, number))
        asyncio.create_task(self.cloud_home(number, session, warning, action))

    async def cloud_home(self, number, session, warning, action="home"):
        from .guiding import guider
        message = warning
        try:
            while self.active or self.mount_job or guider.alive:
                await asyncio.sleep(.25)
            async with self.controls:
                self.mount_job = "cloud-home"
                base = f"/devices/telescope/{number}/"
                if action == "park":
                    await park_mount(local_indi.URL, base)
                    message = warning + " Mount parked."
                else:
                    await local_indi.put(local_indi.URL, base+"gohome", Stop=asyncio.Event())
                    if await local_indi.get(local_indi.URL, base+"tracking"):
                        await local_indi.put(local_indi.URL, base+"tracking", Tracking=False)
                    message = warning + " Mount reached home and tracking is off."
        except Exception as exc:
            message = warning + f" {'Park' if action == 'park' else 'GoTo Home'} failed: {exc}"
        finally:
            self.cloud_warning = message
            guider.error = message
            logging.getLogger(__name__).warning("%s", message)
            if session is not None:
                with connection() as db:
                    db.execute("UPDATE guide_sessions SET detail=? WHERE id=?", (message, session))
                    db.execute("INSERT INTO guide_events(session_id,utc,event,detail) VALUES(?,?,?,?)",
                               (session,time.time(),"cloud_home",message))
            if self.mount_job == "cloud-home":
                self.mount_job = None
            self.cloud_home_pending = False

    async def run(self):
        while True:
            with connection() as db:
                queued = db.execute("""
                    SELECT j.*, s.url FROM acquisition_jobs j JOIN servers s ON s.id=j.server_id
                    WHERE j.state='SCHEDULED' AND j.scheduled_at <= ? ORDER BY j.scheduled_at, j.created_at
                """, (time.time(),)).fetchall()
            async with self.controls:
                for job in queued:
                    if (self.pending_accessories or self.manual_focus_moves) and not await self.accessories_idle():
                        break
                    if self.powering_off or self.cloud_home_pending or automation.watch.tripped or len(self.active) >= 4:
                        break
                    from .guiding import guider
                    if guider.camera == job["camera"] or (job["url"],job["camera"]) in self.video_cameras:
                        continue
                    plan = json.loads(job["plan"])
                    if self.video_filterwheel is not None and plan.get("filterwheel") == self.video_filterwheel:
                        continue
                    guide_camera = plan.get("pre_tasks", {}).get("guide_camera")
                    camera_only_preview = plan.get("preview") and not (plan.get("mount") or guide_camera or plan.get("polar"))
                    if self.mount_job and not (camera_only_preview and
                                               self.mount_job in {"manual-hold","manual-goto","manual-home"}):
                        continue
                    exclusive_accessories = bool(guide_camera or plan.get("refocus") or plan.get("filterwheel"))
                    if self.active and exclusive_accessories and not plan.get("cohort"):
                        continue
                    cohort = plan.get("cohort")
                    if self.active and (cohort or self.cohorts) and not (cohort and set(self.cohorts.values()) == {cohort}):
                        continue
                    if cohort and not self.active:
                        members = [row for row in queued if json.loads(row["plan"]).get("cohort") == cohort]
                        if len(members) != plan["cohort_size"] or any(row["camera"] == guider.camera for row in members):
                            continue
                    if plan.get("mount") and self.active:
                        break
                    if any(identity == job["identity"] or endpoint == (job["url"], job["camera"])
                           for identity, endpoint, _, _ in self.active.values()):
                        continue
                    with connection() as db:
                        claimed = db.execute(
                            "UPDATE acquisition_jobs SET state='PREPARING' WHERE id=? AND state='SCHEDULED'",
                            (job["id"],))
                        if not claimed.rowcount:
                            continue
                    if cohort:
                        self.cohorts[job["id"]] = cohort
                    if plan.get("mount") or (exclusive_accessories and not cohort and not camera_only_preview):
                        self.mount_job = job["id"]
                    stop = asyncio.Event()
                    task = asyncio.create_task(self.capture(job, stop))
                    self.active[job["id"]] = (job["identity"], (job["url"], job["camera"]), stop, task)
            await asyncio.sleep(0.5)

    async def accessories_idle(self):
        for url,base,kind in tuple(self.pending_accessories):
            try:
                member = "position" if kind=="filterwheel" else "ismoving"
                value = await local_indi.get(url,base+member)
                if (kind!="filterwheel" and value is False) or (kind=="filterwheel" and type(value) is int and value>=0):
                    self.pending_accessories.discard((url,base,kind))
            except (httpx.HTTPError, ValueError):
                continue
        return not self.pending_accessories and not self.manual_focus_moves

    async def shutdown(self):
        if self.manual_hold:
            self.manual_hold.stop.set()
            if self.manual_hold.task is not None:
                await self.manual_hold.task
        interrupted = list(self.active)
        for _, _, stop, _ in self.active.values():
            stop.set()
        await asyncio.gather(*(value[3] for value in self.active.values()), return_exceptions=True)
        automation.pause_jobs(interrupted, automation.INTERRUPTED)
        await asyncio.gather(*self.previews, return_exceptions=True)

    async def capture(self, job, stop):
        camera = Camera(job["url"], job["camera"])
        ident = job["id"]
        issued = False
        can_abort = False
        failed = False
        comet_custom = False
        comet_guiding = False
        comet_table = None
        restore_solve_gain = None
        panel = None
        try:
            if await camera_identity(job["url"], job["camera"]) != job["identity"]:
                raise ValueError("The configured camera identity changed")
            if not await camera.read("connected") or await camera.read("camerastate") != 0:
                raise ValueError("Camera must be connected and idle")
            can_abort = await camera.read("canabortexposure", optional=True) is True
            sensor_pattern = await camera.read("cfapattern", optional=True)
            bayer_x = bayer_y = None
            if sensor_pattern:
                bayer_x = await camera.read("bayeroffsetx", optional=True)
                bayer_y = await camera.read("bayeroffsety", optional=True)
            plan = Plan.model_validate_json(job["plan"])
            if plan.preview and plan.solve_preview:
                defaults,preset = await motion.active_solve_configuration(camera.url)
                group=plan.groups[0]
                restore_solve_gain = await camera.read("gain",optional=True)
                group.seconds,group.gain=defaults.exposure,defaults.gain
                if defaults.narrowband:
                    group.seconds,group.gain=await motion.narrowband_settings(camera,defaults,defaults.narrowband_exposure,defaults.narrowband_gain)
                if preset:
                    group.seconds=preset.exposure if preset.exposure is not None else group.seconds
                    group.gain=preset.gain if preset.gain is not None else group.gain
            optical_metadata = telescope_metadata(plan.telescope_id, plan.optical_multiplier)
            names = filename_options()
            filter_metadata_wheel = plan.filterwheel
            wheel_detected = bool(filter_metadata_wheel)
            if names.filter and not plan.preview and not filter_metadata_wheel:
                attached = [device for device in await local_indi.present_devices(camera.url)
                            if device["DeviceType"] == "filterwheel"]
                wheel_detected = bool(attached)
                wheels = [device["DeviceNumber"] for device in attached if device["Connected"]]
                if len(wheels) > 1:
                    raise ValueError("Assign the filter wheel in the EFW menu before using filter names in filenames")
                if wheels:
                    filter_metadata_wheel = wheels[0]
            tethered = dslr.device_is_dslr(plan.camera)
            mount = motion.Mount(server_url(plan.mount.server_id),plan.mount) if plan.mount else None
            if mount and not mount.config.solve_focal_mm and optical_metadata.get("FOCALLEN"):
                mount.config.solve_focal_mm = optical_metadata["FOCALLEN"]
            def update(name, detail=None, ends=None):
                state(ident,name,detail,ends)
            if mount:
                await mount.preflight()
                if plan.pointings and not plan.pre_tasks.center and not plan.comet:
                    await imaging_pointing(mount,plan.pointings[0],False, acknowledged=plan.acknowledge_manual_pointing)
            if plan.polar:
                def polar_update(name, detail=None, ends=None):
                    if name == "PLATE_SOLVING":
                        polar_counts[ident] = polar_counts.get(ident, 0) + 1
                    update(name, detail, ends)
                result = await motion.polar(camera,mount,plan.polar,stop,polar_update)
                state(ident,"COMPLETED",json.dumps(result))
                return
            needs_setpoint = plan.pre_tasks.cooler_on or any(group.temperature is not None for group in plan.groups)
            can_set_temperature = needs_setpoint and await camera.read("cansetccdtemperature", optional=True) is True
            if plan.pre_tasks.cooler_on and await camera.read("canswitchcooler", optional=True):
                update("PREPARING", "Turning on the camera cooler")
                target_temperature = next((group.temperature for group in plan.groups if group.temperature is not None), None)
                if target_temperature is None:
                    target_temperature = camera.saved_setpoint()
                await camera.write("cooleron", CoolerOn=True)
                if can_set_temperature and target_temperature is not None:
                    await camera.write("setccdtemperature", SetCCDTemperature=target_temperature)
            guide_profile = None
            if plan.pre_tasks.guide_camera:
                if job["camera"] == plan.pre_tasks.guide_camera:
                    raise ValueError("The main and guide cameras must be different devices")
                guide_profile = await plan_guider(plan.mount.number if plan.mount else plan.pre_tasks.guide_mount, plan.pre_tasks.guide_camera,
                                                   *([plan.pre_tasks.guide_profile] if plan.pre_tasks.guide_profile is not None else []))
            if guide_profile and not plan.mount:
                from .guiding import guider
                async with self.guide_start:
                    if not guider.alive:
                        self.plan_guiding[plan.cohort or ident] = guide_profile[0]
                        await restart_guider(stop,guide_profile)
                    elif guider.ident!=guide_profile[0]:
                        raise ValueError("Another guide profile is already running")
            dither_interval = 0 if plan.comet else plan.pre_tasks.dither_every
            dither_distance = plan.pre_tasks.dither_pixels
            dither_ra_only = False
            if not plan.comet and guide_profile and guide_profile[1].dither_enabled is not None:
                settings = guide_profile[1]
                dither_interval = settings.dither_every if settings.dither_enabled else 0
                dither_distance = settings.dither_pixels
                dither_ra_only = settings.dither_ra_only
            pointings = plan.pointings or [None]
            panel_size = sum(group.count for group in plan.groups)
            with connection() as db:
                saved_frames = db.execute(
                    "SELECT sequence,metadata FROM exposure_records WHERE job_id=?", (ident,)).fetchall()
            saved = {row["sequence"] for row in saved_frames}
            flipped_panels = {metadata.get("PANEL") for row in saved_frames
                              if (metadata := json.loads(row["metadata"])).get("MERFLIP")}
            focus_progress = RefocusProgress(time.monotonic())
            focus_key = None
            if plan.preview and plan.refocus and plan.refocus.preview_session:
                focus_key = (plan.refocus.preview_session,plan.camera,plan.refocus.focuser)
                focus_progress = self.preview_focus.get(focus_key,focus_progress)
            # Focus belongs to the filter in the wheel when the plan starts.
            focus_slot = offset_focuser = None
            if plan.filterwheel and plan.workspace in ("planner", "autorun"):
                offset_focuser = plan.refocus.focuser if plan.refocus else plan.focus_focuser or assigned_focuser()
            index = 0
            frame_overhead = 5.0
            flat_settings = flats.settings(job["identity"])
            panel = cap = None
            covered = False
            if any(g.auto_flat or g.matching_dark for g in plan.groups):
                panel, cap = flats.accessories(camera.url)
            async def confirm_illumination(dark, *, probe=False):
                if dark and panel:
                    await flats.switch(camera.url,panel,"FLAT_LIGHT_CONTROL","FLAT_LIGHT_OFF")
                if cap:
                    await flats.switch(camera.url,cap,"CAP_PARK","PARK" if dark or panel is cap else "UNPARK")
                    if panel and not dark:
                        await flats.switch(camera.url,panel,"FLAT_LIGHT_CONTROL","FLAT_LIGHT_ON")
                    return
                event = self.cover_requests[ident] = asyncio.Event()
                if dark:
                    purpose = "a matching dark probe" if probe else "the matching dark flats"
                    state(ident,"WAITING_COVER",f"Turn off the panel and cover the telescope for {purpose}.")
                else:
                    state(ident,"WAITING_LIGHT","Uncover the telescope and restore flat illumination to continue.")
                while not event.is_set():
                    motion.ensure_not_cancelled(stop)
                    await asyncio.sleep(.25)
                self.cover_requests.pop(ident,None)
                if panel and not dark:
                    await flats.switch(camera.url,panel,"FLAT_LIGHT_CONTROL","FLAT_LIGHT_ON")

            for panel_index,pointing in enumerate(pointings):
                lights = 0
                flipped = panel_index + 1 in flipped_panels

                def flip_progress(phase, due=None):
                    previous = meridian_progress.get(ident,{})
                    started = previous.get("started_at") if previous.get("phase")==phase else None
                    meridian_progress[ident] = {"phase":phase,"due":due,"started_at":started or time.time()}

                if pointing and any(index+offset not in saved for offset in range(1,panel_size+1)):
                    if ident in self.pausing and not stop.is_set():
                        state(ident,"PAUSED")
                        return
                    motion.ensure_not_cancelled(stop)
                    resume_guiding = False
                    if plan.meridian_flip or plan.pre_tasks.guide_camera:
                        resume_guiding = await stop_guider(stop)
                    if plan.meridian_flip:
                        await wait_before_initial_pointing(mount, pointing, plan.meridian_flip, stop, update, flip_progress)
                        meridian_progress.pop(ident,None)
                    if plan.filterwheel is not None and plan.groups[0].filter_slot is not None and (plan.comet or plan.pre_tasks.center):
                        await prepare_filter(camera.url,plan.filterwheel,plan.groups[0].filter_slot,stop)
                    if plan.comet:
                        if plan.comet.mode=="comet" and not await mount.read("customtracking"):
                            raise ValueError("The mount does not expose custom equatorial tracking. Choose Track on stars.")
                        cfg=plan.mount
                        if not plan.comet.manual:
                            stamp=datetime.now(timezone.utc)
                            comet_table=await comets.fetch_ephemeris(plan.comet.designation,cfg.latitude,cfg.longitude,cfg.elevation,stamp)
                            position=comet_table.at(datetime.now(timezone.utc))
                            pointing=motion.Pointing(ra=position[0],dec=position[1])
                        await mount.check_target_altitude(pointing.sky())
                        await local_indi.put(mount.url,mount.path+"trackingmode",Mode="sidereal")
                        await motion.center(camera,mount,pointing,stop,update)
                        if not await mount.read("tracking"):
                            await local_indi.put(mount.url,mount.path+"tracking",Tracking=True)
                        if guide_profile:
                            update("PREPARING","Starting guiding and waiting for settlement")
                            await restart_guider(stop,guide_profile)
                            comet_guiding=True
                    elif plan.pre_tasks.center:
                        await motion.center(camera,mount,pointing,stop,update,meridian_options=plan.meridian_flip)
                    if not plan.comet and (resume_guiding or plan.pre_tasks.guide_camera):
                        update("PREPARING", "Waiting for guiding to settle")
                        if guide_profile:
                            self.plan_guiding[plan.cohort or ident] = guide_profile[0]
                        await restart_guider(stop,guide_profile)
                for group in plan.groups:
                    if (group.matching_dark or group.auto_flat) and all(i in saved for i in range(index+1,index+group.count+1)):
                        index += group.count
                        continue
                    flat_tuned = False
                    if group.matching_dark:
                        with connection() as db:
                            source = db.execute("SELECT metadata FROM exposure_records WHERE job_id=? AND sequence=?",
                                                (ident,group.matching_dark)).fetchone()
                        if not source:
                            raise ValueError("Matching flat is missing. Cannot capture dark flats.")
                        original = json.loads(source[0])
                        await flats.restore_format(camera,original)
                        group = group.model_copy(update={"seconds":original["EXPTIME"],"gain":original.get("GAIN"),
                                                         "offset":original.get("OFFSET"),"binning":original.get("XBINNING"),
                                                         "temperature":original.get("SET-TEMP")})
                        if not covered:
                            await confirm_illumination(True)
                            covered = True
                    if group.auto_flat and group.flat_reference:
                        reference = flats.reference(group.flat_reference,job["identity"])
                        await flats.restore_format(camera,reference)
                        group = group.model_copy(update={"gain":reference.get("GAIN"),"offset":reference.get("OFFSET"),
                                                         "binning":reference.get("XBINNING"),
                                                         "temperature":reference.get("SET-TEMP",reference.get("CCD-TEMP"))})
                        if reference.get("FOCUSPOS") is not None:
                            if not plan.focus_focuser:
                                raise ValueError("Assign the focuser used for the reference light.")
                            from .focus import FocusDevice
                            focuser = FocusDevice(camera.url,plan.focus_focuser,None)
                            await focuser.initialize()
                            await focuser.move(int(reference["FOCUSPOS"]),stop)
                    temperature_ready = False
                    for _ in (itertools.count() if plan.preview_loop else range(group.count)):
                        index += 1
                        should_dither = (group.frame=="Light" and lights>0 and dither_interval>0
                                         and lights%dither_interval==0)
                        lights += int(group.frame=="Light")
                        if index in saved:
                            continue
                        if ident in self.pausing and not stop.is_set():
                            state(ident, "PAUSED")
                            return
                        if stop.is_set():
                            raise Cancelled("Acquisition cancelled")
                        if pointing and plan.meridian_flip and not flipped:
                            from .meridian import minutes_from_meridian, meridian_pier_side
                            if await meridian_pier_side(mount,plan.meridian_flip) != 0:
                                flip_progress("countdown",time.time()+max(0,(plan.meridian_flip.minutes_after-minutes_from_meridian(pointing.sky(),mount.location))*60/1.0027379))
                            else:
                                meridian_progress.pop(ident,None)
                            flipped = await flip_if_due(camera, mount, pointing, group.seconds + frame_overhead + group.delay,
                                                        plan.meridian_flip, stop, update, flip_progress)
                            if flipped:
                                with connection() as db:
                                    db.execute("INSERT OR REPLACE INTO acquisition_meridian_flips VALUES(?,?,?)",
                                               (ident,panel_index+1,time.time()))
                                meridian_progress.pop(ident,None)
                            if flipped and plan.refocus:
                                focus_progress.flip_pending = True
                        if guide_profile:
                            await self.prepare_guided_frame(plan,index,stop,update,
                                                            dither_distance if should_dither else None,dither_ra_only)
                        state(ident, "PREPARING")
                        if not plan.preview:
                            check_storage_mount()
                            root, _ = roots()
                            root.mkdir(parents=True, exist_ok=True)
                            min_free = float(os.environ.get("ASTROAPP_MIN_FREE_GB", "20")) * 1024**3
                            if shutil.disk_usage(root).free < min_free:
                                raise ValueError("Image storage is below the configured free-space minimum")
                        if await camera.read("camerastate") != 0:
                            raise ValueError("Camera is busy or in an error state")
                        low, high = await camera.read("exposuremin"), await camera.read("exposuremax")
                        if not group.auto_flat and not low <= group.seconds <= high:
                            raise ValueError(f"Exposure must be between {low} and {high} seconds")
                        for member, value in (("gain", group.gain), ("offset", group.offset)):
                            if value is not None:
                                if tethered and member == "gain":
                                    if value not in (await camera.read("isochoices", optional=True) or []):
                                        raise ValueError("The camera does not report the requested ISO")
                                elif await camera.read(member, optional=True) is None:
                                    raise ValueError(f"Camera does not support {member}")
                                await camera.write(member, **{member.capitalize(): value})
                        if can_set_temperature and group.temperature is not None:
                            await camera.write("setccdtemperature", SetCCDTemperature=group.temperature)
                            if group.frame != "Light" and not temperature_ready:
                                actual = await camera.read("ccdtemperature", optional=True)
                                if actual is None:
                                    raise ValueError("Camera temperature is unavailable for matching calibration frames")
                                if abs(actual-group.temperature) > 1:
                                    if await camera.read("canswitchcooler", optional=True) and not await camera.read("cooleron", optional=True):
                                        await camera.write("cooleron", CoolerOn=True)
                                        await camera.write("setccdtemperature", SetCCDTemperature=group.temperature)
                                    state(ident, "PREPARING", f"Waiting for sensor to reach {group.temperature:g} °C")
                                    diagnostic_trace.record("acquisition", "cooling", job=ident, camera=plan.camera,
                                                            actual=actual, target=group.temperature)
                                    deadline = time.monotonic()+600
                                    while abs(actual-group.temperature) > 1:
                                        motion.ensure_not_cancelled(stop)
                                        if time.monotonic() >= deadline:
                                            raise ValueError("Camera did not reach the calibration temperature within 1 °C")
                                        await asyncio.sleep(2)
                                        actual = await camera.read("ccdtemperature")
                                temperature_ready = True
                        if group.binning is not None and not tethered:
                            for axis in ("x", "y"):
                                maximum = await camera.read("maxbin" + axis)
                                if group.binning > maximum:
                                    raise ValueError(f"Selected binning exceeds MaxBin{axis.upper()}")
                            for axis in ("x", "y"):
                                await camera.write("bin" + axis, **{"Bin" + axis.upper(): group.binning})
                                await camera.write("start" + axis, **{"Start" + axis.upper(): 0})
                                length = await camera.read("camerasize" + axis)
                                await camera.write("num" + axis, **{"Num" + axis.upper(): length // group.binning})
                        filter_name = None
                        if plan.focus_group or plan.filterwheel or plan.refocus:
                            if plan.focus_group:
                                await self.wait_camera_group(plan,index,"focus-ready",stop)
                            do_shared = not plan.focus_group or plan.focus_owner==plan.camera
                            if do_shared:
                                slot = None
                                if plan.filterwheel:
                                    slot,filter_name,previous_slot = await prepare_filter(camera.url,plan.filterwheel,group.filter_slot,stop)
                                    if offset_focuser and slot != focus_slot and group.frame == "Light":
                                        from .filter_settings import read
                                        filter_names = await local_indi.get(camera.url, f"/devices/filterwheel/{plan.filterwheel}/names")
                                        position = read(plan.filterwheel, filter_names)[slot]["position"]
                                        if position is not None:
                                            from .focus import FocusDevice
                                            device = FocusDevice(camera.url, offset_focuser, plan.refocus.limit if plan.refocus else None)
                                            await device.initialize()
                                            update("FOCUSING", f"Moving to {filter_name} focus position {position}")
                                            await device.move(position, stop)
                                        focus_slot = slot
                                    if focus_progress.filter_slot is None and previous_slot>=0:
                                        focus_progress.filter_slot=previous_slot
                                if plan.refocus and group.frame=="Light":
                                    from .focus import automatic_refocus, FocusDevice
                                    policy = plan.refocus
                                    device = FocusDevice(camera.url,policy.focuser,policy.limit)
                                    temperature = await device.read("temperature",optional=True) if policy.temperature_change else None
                                    if policy.temperature_change and temperature is None:
                                        raise ValueError("Temperature refocus requires a focuser temperature reading")
                                    reasons = focus_progress.reasons(policy,time.monotonic(),panel_index,slot,temperature)
                                    if reasons:
                                        update("FOCUSING","Autofocus: "+", ".join(reasons))
                                        await automatic_refocus(policy,camera,plan.server_id,stop)
                                    focus_progress.note(time.monotonic(),panel_index,slot,temperature,bool(reasons))
                                    if focus_key:
                                        self.preview_focus[focus_key]=focus_progress
                                        while len(self.preview_focus)>32:
                                            self.preview_focus.pop(next(iter(self.preview_focus)))
                            if plan.focus_group:
                                await self.wait_camera_group(plan,index,"focus-completed",stop)
                                if plan.filterwheel and not do_shared:
                                    _,filter_name,_ = await prepare_filter(camera.url,plan.filterwheel,None,stop)
                        width, height = (None, None) if tethered else (await camera.read("numx"), await camera.read("numy"))
                        if not tethered and (width < 1 or height < 1 or width * height > 80_000_000):
                            raise ValueError("Camera dimensions exceed acquisition limits")
                        max_adu = await camera.read("maxadu")
                        camera_name = str(await camera.read("name"))
                        stamp = datetime.now(timezone.utc)
                        metadata = {"OBJECT": plan.target.encode("ascii", "replace").decode(),
                                    "INSTRUME": camera_name.encode("ascii", "replace").decode(),
                                    "CAMUID": str(job["identity"]).encode("ascii", "replace").decode(),
                                    "EXPTIME": group.seconds, "IMAGETYP": group.frame,
                                    "MAXADU": max_adu, **optical_metadata}
                        for key, member in (("GAIN", "gain"), ("OFFSET", "offset"), ("CCD-TEMP", "ccdtemperature"),
                                            ("XBINNING", "binx"), ("YBINNING", "biny"),
                                            ("XPIXSZ", "pixelsizex"), ("YPIXSZ", "pixelsizey")):
                            value = await camera.read(member, optional=True)
                            if value is not None:
                                metadata[key] = value
                        if not filter_name and filter_metadata_wheel and names.filter:
                            _, filter_name, _ = await prepare_filter(camera.url,filter_metadata_wheel,None,stop)
                        if not filter_name and not wheel_detected and names.filter:
                            filter_name = names.manual_filter.strip()
                        if filter_name:
                            metadata["FILTER"] = filter_name.encode("ascii", "replace").decode()
                        if bayer_x is not None and bayer_y is not None and metadata.get("XBINNING") == metadata.get("YBINNING") == 1:
                            sx, sy = await camera.read("startx"), await camera.read("starty")
                            metadata["BAYERPAT"] = bayer_at_origin(bayer_x, bayer_y, sx, sy, sensor_pattern)
                            metadata["XBAYROFF"], metadata["YBAYROFF"] = 0, 0
                        if can_set_temperature and group.temperature is not None:
                            metadata["SET-TEMP"] = group.temperature
                        if stop.is_set():
                            raise Cancelled("Acquisition cancelled")
                        metadata["DATE-OBS"] = datetime.now(timezone.utc).isoformat().removesuffix("+00:00")
                        metadata["TIMESYS"] = "UTC"
                        if plan.sky_angle is not None:
                            metadata["SKYPA"] = plan.sky_angle
                        if plan.rotator is not None:
                            rotator_path=f"/devices/rotator/{plan.rotator}/"
                            with suppress(ValueError):
                                if await local_indi.get(camera.url,rotator_path+"connected") is True:
                                    metadata["ROTANGLE"] = float(await local_indi.get(camera.url,rotator_path+"position"))
                        if group.frame in ("Light","Flat","Dark","Dark flat") and not tethered:
                            metadata.update(WIDTH=width, HEIGHT=height)
                            with suppress(ValueError):
                                metadata.update(flats.capture_format(camera))
                            if plan.focus_focuser and group.frame in ("Light","Flat"):
                                with suppress(ValueError):
                                    metadata["FOCUSPOS"] = await local_indi.get(camera.url, f"/devices/focuser/{plan.focus_focuser}/position")
                        if group.auto_flat and group.flat_reference:
                            for key in ("GAIN","OFFSET","XBINNING","YBINNING","CAPFMT","READMODE","FOCUSPOS","FILTER"):
                                if key in reference and metadata.get(key)!=reference[key]:
                                    raise ValueError(f"Flat {key} differs from the reference light. Restore the light settings.")
                        if group.matching_dark:
                            for key in ("GAIN","OFFSET","XBINNING","YBINNING","CAPFMT","READMODE"):
                                if metadata.get(key)!=original.get(key):
                                    raise ValueError(f"Dark flat {key} differs from the flat. Restore camera settings.")
                            if "CCD-TEMP" in original and abs(metadata.get("CCD-TEMP",999)-original["CCD-TEMP"])>1:
                                raise ValueError("Dark flat temperature differs from the flat by more than 1 °C.")
                        if group.auto_flat and group.frame == "Flat" and not flat_tuned:
                            _, equipment = camera_equipment(camera_name)
                            sensor = equipment.get("sensor_model") or equipment.get("sensor")
                            fraction = flats.target_fraction(camera_name,sensor,flat_settings)
                            minimum = max(low,flat_settings.minimum or 0)
                            maximum = min(high,flat_settings.maximum or high)
                            if minimum > maximum:
                                raise ValueError("Flat exposure limits do not overlap camera limits.")
                            intensity = None
                            seconds = min(maximum,max(minimum,group.seconds))
                            if cap:
                                await flats.switch(camera.url,cap,"CAP_PARK","PARK" if panel is cap else "UNPARK")
                            if panel:
                                await flats.switch(camera.url,panel,"FLAT_LIGHT_CONTROL","FLAT_LIGHT_ON")
                                if "FLAT_LIGHT_INTENSITY" in panel:
                                    intensity = flats.Panel(camera.url,panel)
                                    seconds = flat_settings.panel_seconds or (5 if flats.family(camera_name,sensor) else group.seconds)
                                    if not minimum<=seconds<=maximum:
                                        raise ValueError("Fixed panel exposure is outside the configured limits.")
                            async def capture_probe(seconds, frame, detail):
                                nonlocal issued
                                motion.ensure_not_cancelled(stop)
                                issued = True
                                state(ident,"EXPOSING",f"{detail} · {seconds:g} s",ends=time.time()+seconds)
                                await camera.write("startexposure",Duration=seconds,Light=frame=="Flat",FrameType=frame)
                                deadline = time.monotonic()+seconds+90
                                while not await camera.read("imageready"):
                                    motion.ensure_not_cancelled(stop)
                                    if time.monotonic()>=deadline or await camera.read("camerastate")==5:
                                        raise ValueError("Camera did not deliver a flat probe.")
                                    await asyncio.sleep(.25)
                                data = await local_indi.camera_image(camera.url,camera.base+"imagearray",width,height,max_adu)
                                issued = False
                                return data

                            async def probe(seconds, attempt):
                                data = await capture_probe(seconds,"Flat",f"Flat probe {attempt}/10")
                                result = await asyncio.to_thread(flats.measure,data,max_adu,metadata.get("BAYERPAT"))
                                target = fraction * result.scale
                                offset = None
                                if (not intensity and attempt < 10 and not result.too_bright
                                        and abs(result.mean-target) > .05*target):
                                    offset = await asyncio.to_thread(flats.dark_offset,metadata,seconds,saved_fits)
                                    if offset is None:
                                        await confirm_illumination(True,probe=True)
                                        dark = await capture_probe(seconds,"Dark flat","Measuring matching dark offset")
                                        offset = float(flats.crop(dark).mean())
                                        await confirm_illumination(False)
                                flats.log.info("Flat %s probe %d: target %.1f mean %.1f channels %s exposure %.6f s dark %s",
                                               camera_name,attempt,fraction*result.scale,result.mean,result.channels,seconds,
                                               offset if offset is not None else "not needed")
                                return result,offset
                            seconds,target_adu = await flats.tune(probe,fraction,seconds,minimum,maximum,intensity)
                            group = group.model_copy(update={"seconds":seconds})
                            flat_tuned = True
                        if group.auto_flat:
                            metadata["EXPTIME"] = group.seconds
                            metadata["DATE-OBS"] = datetime.now(timezone.utc).isoformat().removesuffix("+00:00")
                            stamp = datetime.now(timezone.utc)
                        if pointing:
                            metadata.update(OBJRA=pointing.ra,OBJDEC=pointing.dec,PANEL=panel_index+1)
                            if flipped:
                                metadata["MERFLIP"] = True
                                if plan.meridian_flip and plan.meridian_flip.rotate_preview:
                                    metadata["FLIPVIEW"] = 1
                        if plan.cohort:
                            await camera.write("prepareexposure", Light=group.frame in ("Light","Flat"), FrameType=group.frame)
                            state(ident, "PREPARING", "Camera ready. Waiting for the other Side by Side cameras")
                            await self.wait_camera_group(plan,index,"exposure",stop)
                            if stop.is_set():
                                raise Cancelled("Acquisition cancelled")
                        if plan.comet and plan.comet.mode=="comet":
                            stamp=datetime.now(timezone.utc)
                            if stamp >= comet_table.rows[-1][0] or stamp+timedelta(seconds=group.seconds/2) >= comet_table.rows[-1][0]:
                                cfg=plan.mount
                                comet_table=await comets.fetch_ephemeris(plan.comet.designation,cfg.latitude,cfg.longitude,cfg.elevation,stamp)
                            position=comet_table.at(stamp+timedelta(seconds=group.seconds/2))
                            await mount.check_target_altitude(comets.sky(position))
                            ra_rate,dec_rate=comets.rates(position)
                            comet_custom=True
                            await local_indi.put(mount.url,mount.path+"cometrate",RA=ra_rate,Dec=dec_rate)
                            if comet_guiding:
                                from .guiding import guider
                                guider.set_comet_drift(position[2],position[3])
                        issued = True
                        exposure_started = time.monotonic()
                        state(ident, "EXPOSING", ends=time.time() + group.seconds)
                        await camera.write("triggerexposure" if plan.cohort else "startexposure", Duration=group.seconds, Light=group.frame in ("Light", "Flat"), FrameType=group.frame)
                        deadline = time.monotonic() + group.seconds + (180 if tethered else 90)
                        while not await camera.read("imageready"):
                            if guide_profile and group.frame=="Light":
                                from .guiding import guider
                                if guider.error and guider.mode=="Error":
                                    raise ValueError(f"Guiding failed during the exposure: {guider.error}")
                            if stop.is_set():
                                raise Cancelled("Acquisition cancelled")
                            if time.monotonic() >= deadline or await camera.read("camerastate") == 5:
                                raise ValueError("Camera failed to deliver an image before the deadline")
                            await asyncio.sleep(0.25)
                        if stop.is_set():
                            raise Cancelled("Acquisition cancelled")
                        state(ident, "DOWNLOADING")
                        if tethered:
                            width, height = None, None
                            max_adu = await camera.read("maxadu")
                            metadata["MAXADU"] = max_adu
                        pixels = await local_indi.camera_image(camera.url, camera.base + "imagearray", width, height, max_adu)
                        issued = False
                        if group.auto_flat and group.frame == "Flat":
                            result = await asyncio.to_thread(flats.measure,pixels,max_adu,metadata.get("BAYERPAT"))
                            flats.log.info("Flat %s: target %.1f mean %.1f channels %s exposure %.6f s",
                                           camera_name,target_adu,result.mean,result.channels,group.seconds)
                            if result.factor(target_adu,0,.10) is not None:
                                raise ValueError(f"Flat rejected. Mean {result.mean:.0f} ADU, target {target_adu:.0f}. "
                                                 f"Check saturation, channel levels and illumination: {result.channels}")
                            metadata.update(FLATTGT=target_adu,FLATMEAN=result.mean,MAXADU=result.scale)
                            for color,value in result.channels.items():
                                metadata["FLAT"+color.upper()] = value
                        frame_overhead = max(2, time.monotonic() - exposure_started - group.seconds)
                        if plan.preview:
                            jpeg = await asyncio.to_thread(jpeg_preview,pixels,max_width=1920,max_height=1080,
                                                           bayer=metadata.get("BAYERPAT"), max_adu=max_adu,
                                                           white_balance=preview_white_balance_enabled(plan.camera),flat=group.frame=="Flat")
                            stride=1 if plan.solve_preview else max(1,int((pixels.shape[0]*pixels.shape[1]/8_000_000)**.5+.99))
                            sample=pixels[::stride,::stride].copy()
                            key=(job["server_id"],job["camera"])
                            histogram = await asyncio.to_thread(adu_histogram, pixels)
                            self.quick_frames.pop(key,None)
                            self.quick_frames[key]=({"job_id":ident,"sequence":1,"created_at":time.time(),"metadata":metadata,
                                                     "camera":job["camera"],"server_id":job["server_id"],"preview_ready":True},jpeg,sample,histogram)
                            if plan.preview_loop:
                                preview_counts[ident] = preview_counts.get(ident, 0) + 1
                            if len(self.quick_frames)>3:
                                self.quick_frames.pop(next(iter(self.quick_frames)))
                            continue
                        check_storage_mount()
                        fits_path = frame_path(plan.target, camera_name, group, stamp, index, names, metadata)
                        storage_volume = next((item for item in sorted(mounted_storage(), key=lambda item: -len(item["path"]))
                                      if root.is_relative_to(item["path"])), {})
                        fits_path = portable_path(fits_path, storage_volume.get("filesystem"))
                        fits_path = await asyncio.to_thread(store_frame, fits_path, pixels, metadata, root, check_archive=True)
                        jpg_path = Path(ident) / fits_path.with_suffix(".jpg").name
                        with connection() as db:
                            db.execute("INSERT INTO exposure_records VALUES(?,?,?,?,?,?)",
                                       (ident, index, str(fits_path), str(jpg_path), json.dumps(metadata), time.time()))
                            db.execute("INSERT INTO exposure_storage VALUES(?,?,?)", (ident, index, str(root)))
                        if len(self.previews) >= 4:
                            await asyncio.wait(self.previews, return_when=asyncio.FIRST_COMPLETED)
                        task = asyncio.create_task(self.preview(ident, index, jpg_path, pixels, group.frame, max_adu, metadata.get("BAYERPAT"), preview_white_balance_enabled(plan.camera)))
                        self.previews.add(task)
                        task.add_done_callback(self.previews.discard)
                        if group.delay:
                            with suppress(asyncio.TimeoutError):
                                await asyncio.wait_for(stop.wait(), group.delay)
            if comet_guiding:
                from .guiding import guider
                await guider.stop_capture()
                comet_guiding=False
            if comet_custom:
                await local_indi.put(mount.url,mount.path+"trackingmode",Mode="sidereal")
                comet_custom=False
            tasks = plan.after_completion
            if tasks.enabled:
                async with self.controls:
                    complete = await finish_plan(tasks, mount, camera, stop, update)
                    if tasks.shutdown:
                        update("FINISHING", "Preparing to shut down the server")
                        await asyncio.gather(*self.previews, return_exceptions=True)
                        if stop.is_set():
                            raise Cancelled("Server shutdown cancelled")
                        state(ident, "COMPLETED", " · ".join([*complete, "Shutdown requested"]))
                        await poweroff_service()
                        self.powering_off = True
                    else:
                        state(ident, "COMPLETED", " · ".join(complete))
            else:
                state(ident, "COMPLETED")
        except Exception as exc:
            failed = True
            diagnostic_trace.record("acquisition", "failure", job=ident, camera=job["camera"], error=type(exc).__name__)
            detail = str(exc.detail) if isinstance(exc,HTTPException) else str(exc)
            if issued:
                if can_abort:
                    try:
                        await camera.write("abortexposure")
                    except Exception as abort_error:
                        detail += f"; camera abort failed: {abort_error}"
                else:
                    detail += "; driver does not support abort, verify camera state"
            if self.cloud_home_pending:
                detail = self.cloud_warning
            state(ident, "ABORTED" if isinstance(exc, Cancelled) else "FAILED", detail)
        finally:
            if panel:
                try:
                    await flats.switch(camera.url,panel,"FLAT_LIGHT_CONTROL","FLAT_LIGHT_OFF")
                except Exception:
                    flats.log.exception("Failed to turn off flat panel")
            if restore_solve_gain is not None:
                with suppress(ValueError):
                    await camera.write("gain", Gain=restore_solve_gain)
            if comet_guiding:
                from .guiding import guider
                await guider.stop_capture()
            if comet_custom:
                try:
                    await local_indi.put(mount.url,mount.path+"trackingmode",Mode="sidereal")
                except ValueError:
                    logging.getLogger(__name__).exception("Could not restore sidereal tracking after comet imaging")
            cohort = self.cohorts.get(ident)
            owner = cohort or ident
            peers = cohort and any(peer != ident and group == cohort for peer, group in self.cohorts.items())
            if not peers and owner in self.plan_guiding:
                from .guiding import guider
                guide_id = self.plan_guiding.pop(owner)
                if guider.alive and guider.ident == guide_id:
                    try:
                        await guider.stop_capture()
                    except Exception:
                        logging.getLogger(__name__).exception("Could not release the plan's guide camera")
            self.cover_requests.pop(ident,None)
            meridian_progress.pop(ident,None)
            self.active.pop(ident, None)
            if self.mount_job == ident:
                self.mount_job = None
            self.pausing.discard(ident)
            cohort = self.cohorts.pop(ident,None)
            if cohort and (stop.is_set() or failed):
                for peer,peer_cohort in tuple(self.cohorts.items()):
                    if peer_cohort==cohort and peer in self.active:
                        self.active[peer][2].set()
            if cohort and cohort not in self.cohorts.values():
                for key in tuple(self.capture_barriers):
                    if key[0] == cohort:
                        del self.capture_barriers[key]

    async def prepare_guided_frame(self, plan, index, stop, update, distance, ra_only):
        from .guiding import dither, guider

        if plan.cohort:
            leader = await self.wait_camera_group(plan,index,"guide-ready",stop)
        else:
            leader = True
        if leader:
            motion.ensure_not_cancelled(stop)
            if distance is not None and not guider.tracking_only:
                update("PREPARING","Dithering and waiting for guide settlement")
                dither(distance,ra_only)
                await guider.settle(stop)
            else:
                await guider.wait_for_tracking(stop)
        if plan.cohort:
            await self.wait_camera_group(plan,index,"guide-settled",stop)

    async def wait_camera_group(self, plan, index, phase, stop):
        key = (plan.cohort,index,phase)
        barrier = self.capture_barriers.setdefault(key,asyncio.Barrier(plan.cohort_size))
        diagnostic_trace.record("acquisition", "camera-ready", cohort=plan.cohort, camera=plan.camera,
                                frame=index, phase=phase, cameras=plan.cohort_size)
        ready = asyncio.create_task(barrier.wait())
        cancelled = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait((ready, cancelled), return_when=asyncio.FIRST_COMPLETED)
            motion.ensure_not_cancelled(stop)
            leader = ready.result() == 0
            self.capture_barriers.pop(key, None)
            return leader
        finally:
            for task in (ready, cancelled):
                if not task.done():
                    task.cancel()
            await asyncio.gather(ready, cancelled, return_exceptions=True)

    async def preview(self, job, sequence, path, pixels, frame_type, max_adu, bayer, white_balance=False):
        try:
            await asyncio.to_thread(store_preview, path, pixels, bayer, max_adu, white_balance, frame_type)
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Preview failed for job %s: %s", job, exc)

        if frame_type == "Light":
            from .quality import analyze

            try:
                result = await asyncio.to_thread(analyze, pixels, max_adu)
                with connection() as db:
                    db.execute("INSERT INTO image_quality VALUES(?,?,?)", (job, sequence, json.dumps(result)))
            except Exception:
                import logging
                logging.getLogger(__name__).exception("Image quality analysis failed for job %s", job)


coordinator = Coordinator()


def acquire_controller():
    stream = database_path().with_suffix(".controller.lock").open("a")
    try:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        raise RuntimeError("Another process owns this AstroApp database controller") from None
    with connection() as db:
        automation.recover_interrupted(db)
    return stream


@router.get("/acquisition")
def jobs():
    return status()


@router.post("/acquisition", status_code=201)
async def submit(plan: Plan, digest=Depends(security.require_session)):
    if plan.after_completion.shutdown:
        account = security.session(digest)
        if not account or account["role"] != "administrator":
            raise HTTPException(403, "Administrator permission is required to shut down the server")
        try:
            await poweroff_service(verify=True)
        except (OSError, ValueError) as exc:
            raise HTTPException(503, str(exc)) from exc
    plan.cohort = None
    plan.focus_group = False
    plan.cohort_size = 1
    return {"id": (await queue_plans([plan]))[0]}


class ParallelPlan(BaseModel):
    plans: list[Plan] = Field(min_length=2, max_length=3)


@router.post("/acquisition/parallel", status_code=201)
async def submit_parallel(body: ParallelPlan):
    if any(dslr.device_is_dslr(plan.camera) for plan in body.plans):
        raise HTTPException(422, "DSLR and mirrorless cameras can only be used as a single main camera")
    if any(plan.mount or plan.polar for plan in body.plans):
        raise HTTPException(422, "Side by Side supports camera-only acquisition.")
    if len({(p.pre_tasks.guide_camera,p.pre_tasks.guide_mount,p.pre_tasks.guide_profile,p.pre_tasks.dither_every,p.pre_tasks.dither_pixels) for p in body.plans}) != 1:
        raise HTTPException(422,"Side by Side cameras must use the same guiding and dither settings")
    if len({plan.start for plan in body.plans}) != 1:
        raise HTTPException(422, "All cameras must have the same start time")
    if len({sum(group.count for group in plan.groups) for plan in body.plans}) != 1:
        raise HTTPException(422, "Synchronized cameras must have the same exposure count")
    if body.plans[0].pre_tasks.guide_camera and len({tuple((group.frame,group.count) for group in plan.groups) for plan in body.plans}) != 1:
        raise HTTPException(422,"Guided Side by Side cameras must use the same frame types and counts")
    shared = any(plan.refocus or plan.filterwheel for plan in body.plans)
    if shared:
        if len({tuple((group.frame,group.count,group.filter_slot) for group in plan.groups) for plan in body.plans})!=1:
            raise HTTPException(422,"Side by Side refocus requires matching frame and filter groups")
        if len({plan.filterwheel for plan in body.plans})!=1:
            raise HTTPException(422,"Side by Side requires a common filter wheel")
        policies = [plan for plan in body.plans if plan.refocus]
        if len(policies)>1:
            raise HTTPException(422,"Assign the shared focuser to one Side by Side camera")
    cohort = uuid.uuid4().hex
    owner = next((plan.camera for plan in body.plans if plan.refocus),body.plans[0].camera)
    for plan in body.plans:
        plan.cohort, plan.cohort_size = cohort, len(body.plans)
        plan.focus_group = shared
        plan.focus_owner = owner if shared else None
    return {"ids": await queue_plans(body.plans)}


async def prepare_plan(plan):
    if dslr.device_is_dslr(plan.camera) and any(group.offset is not None or
            group.binning not in (None, 1) for group in plan.groups):
        raise HTTPException(422, "DSLR capture uses full resolution without camera cooling or offset")
    if plan.start and not plan.mount and not plan.acknowledge_unmonitored_schedule:
        raise HTTPException(422, "Acknowledge that scheduled camera acquisition lacks automatic weather protection")
    if plan.pre_tasks.guide_camera:
        try:
            await plan_guider(plan.mount.number if plan.mount else plan.pre_tasks.guide_mount, plan.pre_tasks.guide_camera,
                                                   *([plan.pre_tasks.guide_profile] if plan.pre_tasks.guide_profile is not None else []))
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    url = server_url(plan.server_id)
    try:
        if plan.refocus:
            from .focus import FocusDevice
            if plan.refocus.camera!=plan.camera:
                raise ValueError("Choose the main camera associated with the focuser for automatic refocus")
            device = FocusDevice(url,plan.refocus.focuser,plan.refocus.limit)
            if not await device.read("connected") or not await device.read("absolute"):
                raise ValueError("Connect an absolute focuser before enabling automatic refocus")
            if plan.refocus.after_filter and not plan.filterwheel:
                raise ValueError("Assign a filter wheel for filter-change refocus")
            if plan.refocus.temperature_change and await device.read("temperature",optional=True) is None:
                raise ValueError("Temperature refocus requires a focuser temperature reading")
        identity = await camera_identity(url, plan.camera)
        if plan.mount:
            if not shutil.which("solve-field"):
                raise HTTPException(503, "Mount workflows require Astrometry.net")
            plan.mount.identity = await motion.identity(server_url(plan.mount.server_id),"telescope",plan.mount.number)
            if (plan.pointings and not plan.pre_tasks.center and not plan.comet
                    and (plan.start is None or plan.start.timestamp() <= time.time())):
                mount = motion.Mount(server_url(plan.mount.server_id),plan.mount)
                await mount.preflight()
                await imaging_pointing(mount,plan.pointings[0],False, acknowledged=plan.acknowledge_manual_pointing)
    except PointingMismatch as exc:
        raise HTTPException(409,str(exc)) from exc
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(502, str(exc)) from exc
    return identity


async def queue_plans(plans):
    if any(plan.workspace == "autorun" and any(group.frame != "Light" for group in plan.groups) for plan in plans):
        raise HTTPException(422, "AutoRun captures Light frames only")
    for plan in plans:
        if len(plan.groups)>32 or any(group.matching_dark is not None for group in plan.groups):
            raise HTTPException(422, "Use up to 32 exposure groups. Matching dark flats are generated automatically.")
        if any(group.auto_flat and group.frame!="Flat" for group in plan.groups):
            raise HTTPException(422, "Automatic flat exposure requires a Flat group.")
        if any(group.auto_flat for group in plan.groups):
            if plan.preview or plan.mount or dslr.device_is_dslr(plan.camera):
                raise HTTPException(422, "Automatic flats require a raw INDI camera in Calibration Frames.")
            if len(plans)>1 and any(flats.accessories(local_indi.URL)):
                raise HTTPException(409, "Use one camera at a time with a shared flat panel or motorized cap.")
            start = 1
            darks = []
            for group in plan.groups:
                if group.auto_flat and group.frame == "Flat":
                    darks.append(group.model_copy(update={"frame":"Dark flat","auto_flat":False,"matching_dark":start}))
                start += group.count
            plan.groups.extend(darks)
    identities = [await prepare_plan(plan) for plan in plans]
    if len(set(identities)) != len(identities):
        raise HTTPException(422, "Select a different camera for every slot")
    now = time.time()
    ids = [uuid.uuid4().hex for _ in plans]
    async with coordinator.controls:
        if len(plans) > 1 and (coordinator.active or coordinator.mount_job):
            raise HTTPException(409, "Wait for the current hardware operation before starting multiple cameras")
        with connection() as db:
            db.executemany("INSERT INTO acquisition_jobs VALUES(?,?,?,?,?,?,?,'SCHEDULED',NULL,NULL,?)", [
                (ident, plan.server_id, plan.camera, identity, plan.target, plan.model_dump_json(),
                 plan.start.timestamp() if plan.start else now, now)
                for ident, plan, identity in zip(ids, plans, identities)
            ])
    return ids


@router.post("/acquisition/{job}/covered")
async def confirm_cover(job: str):
    event = coordinator.cover_requests.get(job)
    if event is None:
        raise HTTPException(409, "This job is not waiting for an illumination change.")
    event.set()
    return {"confirmed":True}


@router.get("/acquisition/flat-settings/{server}/{camera}")
async def flat_settings_get(server: int, camera: int):
    url = server_url(server)
    identity = await camera_identity(url,camera)
    model = await Camera(url,camera).read("name")
    _, equipment = camera_equipment(model)
    sensor = equipment.get("sensor_model") or equipment.get("sensor")
    panel, cap = flats.accessories(url)
    return {**flats.settings(identity).model_dump(), "default_percent":100*flats.target_fraction(model,sensor,flats.Settings()),
            "panel":panel.devicename if panel else None,"cap":cap.devicename if cap else None}


@router.put("/acquisition/flat-settings/{server}/{camera}")
async def flat_settings_put(server: int, camera: int, data: flats.Settings):
    return flats.settings(await camera_identity(server_url(server),camera),data)


@router.post("/acquisition/{job}/cancel")
async def cancel(job: str):
    running = coordinator.active.get(job)
    if running:
        cohort = coordinator.cohorts.get(job)
        if cohort:
            for ident, group in coordinator.cohorts.items():
                if group == cohort:
                    coordinator.active[ident][2].set()
        else:
            running[2].set()
        return {"state": "CANCELLING"}
    with connection() as db:
        row = db.execute("SELECT json_extract(plan,'$.cohort') FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
        if row and row[0]:
            found = db.execute("""UPDATE acquisition_jobs SET state='ABORTED' WHERE json_extract(plan,'$.cohort')=?
                                  AND state IN ('SCHEDULED','PAUSED')""", (row[0],))
        else:
            found = db.execute("UPDATE acquisition_jobs SET state='ABORTED' WHERE id=? AND state IN ('SCHEDULED','PAUSED')", (job,))
        if not found.rowcount:
            raise HTTPException(409, "Job is not scheduled or running")
    return {"state": "ABORTED"}


@router.post("/acquisition/{job}/pause")
async def pause(job: str):
    with connection() as db:
        row = db.execute("SELECT json_extract(plan,'$.cohort') FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
    if row and row[0]:
        raise HTTPException(409, "Stop the synchronized batch together")
    if job in coordinator.active:
        coordinator.pausing.add(job)
        return {"state": "PAUSING"}
    with connection() as db:
        changed = db.execute("UPDATE acquisition_jobs SET state='PAUSED' WHERE id=? AND state='SCHEDULED'", (job,))
        if not changed.rowcount:
            raise HTTPException(409, "Job must be scheduled or active")
    return {"state": "PAUSED"}


@router.post("/acquisition/{job}/resume")
async def resume(job: str):
    with connection() as db:
        changed = db.execute("UPDATE acquisition_jobs SET state='SCHEDULED',detail=NULL WHERE id=? AND state='PAUSED'", (job,))
        if not changed.rowcount:
            raise HTTPException(409, "Job must be paused")
    return {"state": "SCHEDULED"}


@router.delete("/acquisition/finished", status_code=204)
async def hide_finished_activity():
    async with coordinator.controls:
        with connection() as db:
            db.execute("""
                INSERT OR IGNORE INTO hidden_acquisition_activity (job_id)
                SELECT id FROM acquisition_jobs WHERE state IN ('COMPLETED', 'FAILED', 'ABORTED')
            """)


@router.delete("/acquisition/{job}", status_code=204)
async def hide_activity(job: str):
    async with coordinator.controls:
        if job in coordinator.active:
            raise HTTPException(409, "Cancel the running acquisition before deleting it")
        with connection() as db:
            row = db.execute("SELECT state FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
            if not row:
                raise HTTPException(404, "Acquisition not found")
            if row["state"] in {"SCHEDULED", "PAUSED"}:
                cohort = db.execute("SELECT json_extract(plan,'$.cohort') FROM acquisition_jobs WHERE id=?", (job,)).fetchone()[0]
                if cohort:
                    db.execute("""UPDATE acquisition_jobs SET state='ABORTED',detail='A camera was removed from the synchronized batch'
                                  WHERE json_extract(plan,'$.cohort')=? AND state='SCHEDULED'""", (cohort,))
                db.execute("UPDATE acquisition_jobs SET state='ABORTED',detail='Removed from queue' WHERE id=?", (job,))
            elif row["state"] not in {"COMPLETED","FAILED","ABORTED"}:
                raise HTTPException(409, "Cancel the running acquisition before deleting it")
            db.execute("INSERT OR IGNORE INTO hidden_acquisition_activity VALUES(?)", (job,))


@router.post("/acquisition/cancel-all")
async def cancel_all():
    from .video import run as video_run
    if video_run.stop:
        video_run.stop.set()
    from .focus import run as focus_run
    if coordinator.mount_job=="focus":
        focus_run.stop.set()
    for _, _, stop, _ in coordinator.active.values():
        stop.set()
    with connection() as db:
        db.execute("UPDATE acquisition_jobs SET state='ABORTED' WHERE state IN ('SCHEDULED','PAUSED')")
    return {"state": "CANCELLING"}


class MountLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float | None = Field(default=None, ge=-500, le=10000)


class Connect(BaseModel):
    connected: bool
    location: MountLocation | None = None


@router.put("/servers/{server}/devices/{kind}/{number}/connection")
async def connect(server: int, kind: str, number: int, body: Connect):
    if kind not in {"camera", "telescope", "focuser", "filterwheel", "rotator", "dome",
                    "switch", "covercalibrator", "observingconditions", "safetymonitor"} or number < 0:
        raise HTTPException(404, "Unknown device category")
    url = server_url(server)
    async with coordinator.controls:
        if kind=="camera" and (url,number) in coordinator.video_cameras:
            raise HTTPException(409,"Stop video capture before reconnecting its camera")
        if kind=="filterwheel" and coordinator.video_filterwheel==number:
            raise HTTPException(409,"Stop the video filter sequence before reconnecting its EFW")
        from .focus import run as focus_run
        if coordinator.mount_job=="focus" and kind in ("camera","focuser","filterwheel") and focus_run.state.get(kind)==number:
            raise HTTPException(409,"Stop the focus session before reconnecting its equipment")
        from .guiding import guider
        with connection() as db:
            mount_driver = db.execute("""
                SELECT mount.id FROM indi_devices AS device JOIN indi_devices AS mount USING (name)
                WHERE device.id=? AND device.kind=? AND mount.kind='telescope'
            """, (number,kind)).fetchone()
        if guider.alive and ((kind=="camera" and guider.camera==number) or
                             (mount_driver and guider.profile.mount==mount_driver[0])):
            raise HTTPException(409, "Stop the guiding session before reconnecting its equipment")
        if coordinator.mount_job and (kind == "telescope" or mount_driver):
            raise HTTPException(409, "A mount workflow has reserved this INDI driver")
        try:
            if kind == "camera":
                identity = await camera_identity(url, number)
                if any(key == identity or endpoint == (url, number)
                       for key, endpoint, _, _ in coordinator.active.values()):
                    raise HTTPException(409, "Camera is reserved by acquisition")
            kwargs = {"Location": body.location.model_dump()} if kind == "telescope" and body.location else {}
            warnings = await local_indi.put(url, f"/devices/{kind}/{number}/connected", Connected=body.connected, **kwargs)
            if kind == "camera" and body.connected:
                await restore_camera_setpoint(url, number)
                await local_indi.apply_camera_default(url, number)
            if kind == "telescope" and body.connected:
                with connection() as db:
                    saved_rate = db.execute("SELECT value FROM app_metadata WHERE key=?", (f"mount_guide_rate:{number}",)).fetchone()
                if saved_rate:
                    base = f"/devices/telescope/{number}/"
                    await local_indi.put(url, base + "guiderate", Rate=float(saved_rate[0]))
            value = await local_indi.get(url, f"/devices/{kind}/{number}/connected")
            if value is not body.connected:
                raise ValueError("Driver connection state did not match the request")
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(502, str(exc)) from exc
    return {"connected": value, **({"warnings": warnings} if warnings else {})}


def camera_key(value):
    key=re.sub(r"[^a-z0-9]", "", str(value or "").lower())
    for prefix in ("zwocamera","zwoccd","zwo","playeroneastronomy","playeroneccd","playerone"):
        if key.startswith(prefix):
            key=key[len(prefix):]
            break
    key = key.removesuffix("camera")
    if key.startswith("asicameraasi"):
        key = key.removeprefix("asicamera")
    return {"poseidoncpro":"poseidonc", "xenam":"xena", "asi715":"asi715mc"}.get(key,key)


@router.get("/images/cameras")
def gallery_cameras():
    with connection() as db:
        return [row[0] for row in db.execute(f"""
            SELECT DISTINCT json_extract(e.metadata, '$.INSTRUME') AS model
            {archive_query(db)} WHERE d.job_id IS NULL AND fits_available(s.root,e.fits_path) AND model IS NOT NULL ORDER BY model
        """)]


@router.get("/images")
def gallery(target: str = Query(default="",max_length=100), camera: str = Query(default="",max_length=200),
            frame: str = Query(default="",max_length=20), job: str = Query(default="",max_length=64), offset: int = Query(default=0,ge=0),
            limit: int = Query(default=200,ge=1,le=200)):
    with connection() as db:
        db.create_function("camera_key",1,camera_key,deterministic=True)
        rows = db.execute(f"""SELECT e.job_id, e.sequence, e.metadata, e.created_at, e.preview_path, j.camera, j.server_id,
                                    q.result AS quality
                             {archive_query(db)} JOIN acquisition_jobs j ON j.id=e.job_id LEFT JOIN image_quality q USING(job_id, sequence)
                             WHERE d.job_id IS NULL AND fits_available(s.root,e.fits_path) AND (?='' OR instr(lower(json_extract(e.metadata,'$.OBJECT')),lower(?))>0)
                             AND (?='' OR camera_key(json_extract(e.metadata,'$.INSTRUME'))=?)
                             AND (?='' OR json_extract(e.metadata,'$.IMAGETYP')=?) AND (?='' OR e.job_id=?)
                             ORDER BY e.created_at DESC, e.job_id, e.sequence DESC LIMIT ? OFFSET ?
                          """, (target,target,camera,camera_key(camera),frame,frame,job,job,limit,offset)).fetchall()
    preview_root = roots()[1]
    return [{"job_id": row["job_id"], "sequence": row["sequence"], "created_at": row["created_at"],
             "metadata": json.loads(row["metadata"]), "camera":row["camera"], "server_id":row["server_id"], "preview_ready": (preview_root / row["preview_path"]).is_file(),
             "quality": json.loads(row["quality"]) if row["quality"] else None} for row in rows]


@lru_cache(maxsize=32)
def fits_histogram(path, modified, size):
    from astropy.io import fits
    return adu_histogram(fits.getdata(path, memmap=False))


@router.get("/images/{job}/{sequence}/histogram")
def image_histogram(job: str, sequence: int):
    path = saved_fits(job, sequence)
    try:
        stat = path.stat()
        return fits_histogram(path, stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError) as exc:
        raise HTTPException(422, "The linear image histogram is unavailable") from exc


@lru_cache(maxsize=8)
def flat_inspection_preview(path, modified, size):
    from astropy.io import fits
    pixels, header = fits.getdata(path, header=True, memmap=False)
    return jpeg_preview(pixels, max_width=int(os.getenv("ASTROAPP_JPEG_WIDTH","1920")),
                        max_height=int(os.getenv("ASTROAPP_JPEG_HEIGHT","1080")),
                        quality=int(os.getenv("ASTROAPP_JPEG_QUALITY","85")),
                        bayer=header.get("BAYERPAT"), max_adu=header.get("MAXADU"), flat=True)


@router.get("/images/{job}/{sequence}/{kind}")
def image_file(job: str, sequence: int, kind: Literal["fits", "jpeg"]):
    path = saved_fits(job, sequence)
    if kind == "fits":
        return FileResponse(path, media_type="application/fits", filename=path.name)
    with connection() as db:
        row = db.execute("SELECT preview_path,metadata FROM exposure_records WHERE job_id=? AND sequence=?",
                         (job, sequence)).fetchone()
    if row is None:
        raise HTTPException(404, "Image not found")
    if json.loads(row["metadata"]).get("IMAGETYP") == "Flat":
        stat = path.stat()
        return Response(flat_inspection_preview(path, stat.st_mtime_ns, stat.st_size),media_type="image/jpeg")
    root = roots()[1]
    path = (root / row[0]).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Image file not available")
    return FileResponse(path, media_type="image/jpeg")


def remove_image(job, sequence):
    with connection() as db:
        row = db.execute("""SELECT j.state,e.preview_path FROM acquisition_jobs j JOIN exposure_records e
                            ON j.id=e.job_id WHERE j.id=? AND e.sequence=?""", (job, sequence)).fetchone()
        if not row:
            raise HTTPException(404, "Image record not found")
        if row["state"] not in {"COMPLETED","FAILED","ABORTED"} or coordinator.previews:
            raise HTTPException(409, "Wait for acquisition and preview processing to finish")
        path = saved_fits(job, sequence)
        preview = archive_path(default_roots()[1], row["preview_path"])
        try:
            path.unlink()
        except OSError as exc:
            raise HTTPException(409, f"Unable to delete the FITS file: {exc.strerror}") from exc
        db.execute("INSERT OR IGNORE INTO deleted_images VALUES(?,?)", (job, sequence))
        if preview:
            with suppress(OSError):
                preview.unlink(missing_ok=True)


@router.delete("/images/{job}/{sequence}", status_code=204)
async def delete_image(job: str, sequence: int):
    async with coordinator.controls:
        await asyncio.to_thread(remove_image, job, sequence)


class ImageReference(BaseModel):
    job_id: str = Field(min_length=1, max_length=64)
    sequence: int = Field(ge=1)


class ImageDeletion(BaseModel):
    images: list[ImageReference] = Field(min_length=1, max_length=200)


def remove_selected_images(images):
    deleted, failed = [], []
    for job, sequence in dict.fromkeys((item.job_id, item.sequence) for item in images):
        entry = {"job_id": job, "sequence": sequence}
        try:
            remove_image(job, sequence)
        except HTTPException as exc:
            failed.append({**entry, "reason": exc.detail})
        else:
            deleted.append(entry)
    return {"deleted": deleted, "failed": failed}


@router.post("/acquisition/delete-images")
async def delete_images(data: ImageDeletion):
    async with coordinator.controls:
        return await asyncio.to_thread(remove_selected_images, data.images)


@router.get("/acquisition/{job}/report")
def report(job: str, format: Literal["csv", "json"] = "json"):
    import csv
    import io
    from fastapi.responses import Response

    with connection() as db:
        summary = db.execute("SELECT id, target, state, detail, scheduled_at, created_at FROM acquisition_jobs WHERE id=?",
                             (job,)).fetchone()
        if not summary:
            raise HTTPException(404, "Acquisition job not found")
        rows = db.execute("SELECT sequence, metadata, created_at FROM exposure_records WHERE job_id=? ORDER BY sequence",
                          (job,)).fetchall()
    frames = [{"sequence": row["sequence"], "saved_at_utc": datetime.fromtimestamp(row["created_at"], timezone.utc).isoformat(),
               **json.loads(row["metadata"])} for row in rows]
    total = sum(float(frame["EXPTIME"]) for frame in frames if frame["IMAGETYP"] == "Light")
    if format == "json":
        return {**dict(summary), "exposures": frames, "stored_exposure_count": len(frames), "light_integration_seconds": total}
    output = io.StringIO()
    columns = ["sequence", "saved_at_utc", "OBJECT", "INSTRUME", "DATE-OBS", "EXPTIME", "IMAGETYP",
               "GAIN", "OFFSET", "CCD-TEMP", "XBINNING", "YBINNING", "MAXADU", "PANEL", "OBJRA", "OBJDEC"]
    writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for frame in frames:
        # Prevent target and driver text from being interpreted as spreadsheet formulas.
        writer.writerow({key: "'" + value if isinstance(value, str) and value.lstrip()[:1] in ("=", "+", "-", "@")
                         else value for key, value in frame.items()})
    return Response(output.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="acquisition-{summary["id"]}.csv"'})


class BackgroundAnalysis(BaseModel):
    job_id: str
    sequence: int = Field(ge=1)
    bias_adu: float = Field(ge=0, allow_inf_nan=False)
    electrons_per_adu: float = Field(gt=0, allow_inf_nan=False)
    dark_e_per_pixel_s: float = Field(ge=0, allow_inf_nan=False)
    read_noise_e: float = Field(gt=0, allow_inf_nan=False)
    factor: float = Field(default=10, gt=0, allow_inf_nan=False)
    max_exposure_s: float = Field(gt=0, le=86400, allow_inf_nan=False)


@router.post("/images/background-estimate")
def background_estimate(data: BackgroundAnalysis):
    from .calculations import measured_background

    saved_fits(data.job_id, data.sequence)

    with connection() as db:
        row = db.execute("""SELECT metadata, result FROM exposure_records JOIN image_quality USING(job_id, sequence)
                            WHERE job_id=? AND sequence=?""", (data.job_id, data.sequence)).fetchone()
    if not row:
        raise HTTPException(404, "Analyzed light frame not found")
    frame, measurement = json.loads(row["metadata"]), json.loads(row["result"])
    try:
        return measured_background(
            background_adu=measurement["background_adu"], saturation=measurement["saturated_percent"],
            exposure_s=frame["EXPTIME"], **data.model_dump(exclude={"job_id","sequence"})
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class FilterNames(BaseModel):
    names: list[str] = Field(min_length=1, max_length=64)
    offsets: list[int] | None = Field(default=None, max_length=64)
    filter_ids: list[int | None] | None = Field(default=None, max_length=64)
    positions: list[int | None] | None = Field(default=None, max_length=64)

    @field_validator("names")
    @classmethod
    def validate_names(cls, names):
        names = [name.strip() for name in names]
        if any(not name or len(name) > 64 or not name.isprintable() for name in names):
            raise ValueError("Each filter name must contain 1–64 printable characters")
        return names


@router.put("/servers/{server}/devices/filterwheel/{number}/filter-names")
async def set_filter_names(server: int, number: int, body: FilterNames):
    if number < 0:
        raise HTTPException(404, "Unknown device")
    url = server_url(server)
    base = f"/devices/filterwheel/{number}/"
    async with coordinator.controls:
        if coordinator.video_filterwheel == number or coordinator.active or coordinator.mount_job or not await coordinator.accessories_idle():
            raise HTTPException(409, "Wait for active hardware operations to finish")
        try:
            if await local_indi.get(url, base + "connected") is not True:
                raise HTTPException(409, "Connect the filter wheel before editing slots")
            if await local_indi.get(url, base + "position") < 0:
                raise HTTPException(409, "Wait for the filter wheel to finish moving")
            if body.offsets is not None and (len(body.offsets) != len(body.names) or any(abs(value)>1000000 for value in body.offsets)):
                raise ValueError("Enter one focus offset per slot")
            if body.filter_ids is not None:
                from . import filter_settings
                if body.positions is None or len(body.filter_ids) != len(body.names) or len(body.positions) != len(body.names) or any(pos is not None and not 0 <= pos <= 100000000 for pos in body.positions):
                    raise ValueError("Enter a valid absolute focus position or leave it blank for each slot")
                slots = filter_settings.from_inventory(body.filter_ids, body.positions)
                body.names = [slot["name"] for slot in slots]
            else:
                slots = None
            await local_indi.put(url, base + "names", Names=body.names)
            if slots is not None:
                filter_settings.save(number, slots)
            if body.offsets is not None:
                with connection() as db:
                    db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)", (f"filter_offsets:{number}",json.dumps(body.offsets)))
            return {"names": await local_indi.get(url, base + "names")}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


class FocusLimit(BaseModel):
    limit: int = Field(ge=1,le=100000000)


@router.put("/servers/{server}/devices/focuser/{number}/travel-limit")
async def focus_limit(server: int, number: int, body: FocusLimit):
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job or not await coordinator.accessories_idle():
            raise HTTPException(409,"Wait for hardware operations to finish")
        try:
            url=server_url(server)
            base=f"/devices/focuser/{number}/"
            await local_indi.put(url,base+"maxstep",Limit=body.limit)
            return {"limit":await local_indi.get(url,base+"maxstep")}
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc


class AccessoryPosition(BaseModel):
    position: float = Field(ge=0, allow_inf_nan=False)


@router.put("/servers/{server}/devices/{kind}/{number}/position")
async def accessory_position(server: int, kind: Literal["focuser","filterwheel","rotator"], number: int, body: AccessoryPosition):
    if number < 0:
        raise HTTPException(404,"Unknown device")
    url = server_url(server)
    base = f"/devices/{kind}/{number}/"
    if kind == "focuser":
        return await manual_focuser_position(url, base, body.position)
    async with coordinator.controls:
        if kind == "filterwheel" and coordinator.video_filterwheel == number or coordinator.active or coordinator.mount_job or not await coordinator.accessories_idle():
            raise HTTPException(409,"Wait for active acquisitions or accessory motion to finish")
        try:
            if await local_indi.get(url,base+"connected") is not True:
                raise HTTPException(409,"Connect the device before moving it")
            if kind != "rotator" and not body.position.is_integer():
                raise ValueError("Focuser positions and filter slots must be whole numbers")
            if kind == "rotator":
                if body.position >= 360 or await local_indi.get(url,base+"ismoving") is not False:
                    raise ValueError("Rotator is moving or target angle is outside 0–360 degrees")
                coordinator.pending_accessories.add((url,base,kind))
                await local_indi.put(url,base+"move",Position=body.position)
            else:
                names = await local_indi.get(url,base+"names")
                current = await local_indi.get(url,base+"position")
                if current == -1:
                    raise HTTPException(409,"The filter wheel is already moving")
                if not isinstance(names,list) or body.position >= len(names):
                    raise ValueError("Filter slot is outside the driver's reported range")
                if current != body.position:
                    coordinator.pending_accessories.add((url,base,kind))
                    await local_indi.put(url,base+"position",Position=body.position)
            for _ in range(75):
                current=await local_indi.get(url,base+"position")
                moving=kind!="filterwheel" and await local_indi.get(url,base+"ismoving") is not False
                if not moving and abs(current-body.position) <= (.1 if kind=="rotator" else 0):
                    coordinator.pending_accessories.discard((url,base,kind))
                    return {"position":current}
                await asyncio.sleep(.2)
            raise HTTPException(504,"Driver did not confirm the position. Inspect the accessory before retrying.")
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise HTTPException(502,str(exc)) from exc


class FocusStep(BaseModel):
    direction: Literal[-1, 1]
    step: int = Field(ge=1, le=100000)


@router.put("/servers/{server}/devices/focuser/{number}/focus-step")
async def step_manual_focuser(server: int, number: int, body: FocusStep):
    return await manual_focuser_position(server_url(server),f"/devices/focuser/{number}/",
                                          None,delta=body.direction*body.step)


async def manual_focuser_position(url, base, target, *, delta=None):
    key = (url, base)
    stop = asyncio.Event()
    try:
        async with coordinator.controls:
            if key in coordinator.manual_focus_moves:
                if delta is None:
                    raise HTTPException(409, "The focuser is already moving")
                await local_indi.put(url,base+"halt")
                coordinator.manual_focus_moves[key].set()
                return {"position":await local_indi.get(url,base+"position"),"stopped":True}
            if coordinator.mount_job == "focus":
                if delta is not None and await local_indi.get(url,base+"ismoving"):
                    from .focus import run as focus_run
                    if focus_run.state.get("focuser")==int(base.rstrip("/").split("/")[-1]):
                        focus_run.stop.set()
                        return {"position":await local_indi.get(url,base+"position"),"stopped":True}
                raise HTTPException(409, "The Focus workspace currently controls the focuser")
            if coordinator.active:
                with connection() as db:
                    jobs = db.execute(
                        "SELECT plan FROM acquisition_jobs WHERE id IN (" +
                        ",".join("?" for _ in coordinator.active) + ")", tuple(coordinator.active))
                    if any(not json.loads(row["plan"]).get("preview") for row in jobs):
                        raise HTTPException(409, "Stop the running acquisition before adjusting focus")
            if not await local_indi.get(url, base + "connected") or not await local_indi.get(url, base + "absolute"):
                raise HTTPException(409, "Connect a focuser with absolute positioning")
            if await local_indi.get(url, base + "ismoving"):
                if delta is not None:
                    await local_indi.put(url,base+"halt")
                    return {"position":await local_indi.get(url,base+"position"),"stopped":True}
                raise HTTPException(409, "The focuser is already moving")
            current = await local_indi.get(url, base + "position")
            maximum = await local_indi.get(url, base + "maxstep")
            increment = await local_indi.get(url, base + "maxincrement")
            if delta is not None:
                if abs(delta)>increment:
                    raise HTTPException(422,"Step size exceeds the focuser's maximum increment")
                target=float(max(0,min(maximum,current+delta)))
            if not target.is_integer() or target > maximum or abs(target - current) > increment:
                raise HTTPException(422, "Enter a whole position within the focuser travel and maximum increment")
            if current == target:
                return {"position": current, "stopped": False}
            coordinator.manual_focus_moves[key] = stop
            await local_indi.put(url, base + "move", Position=target)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            moving = await local_indi.get(url, base + "ismoving")
            current = await local_indi.get(url, base + "position")
            if not moving and (stop.is_set() or current == target):
                return {"position": current, "stopped": stop.is_set()}
            await asyncio.sleep(.15)
        raise HTTPException(504, "The focuser did not confirm the final position")
    except (ValueError, TypeError) as exc:
        raise HTTPException(502, str(exc)) from exc
    finally:
        if coordinator.manual_focus_moves.get(key) is stop:
            coordinator.manual_focus_moves.pop(key)


@router.put("/servers/{server}/devices/focuser/{number}/focus-stop")
async def stop_manual_focuser(server: int, number: int):
    url, base = server_url(server), f"/devices/focuser/{number}/"
    async with coordinator.controls:
        stop = coordinator.manual_focus_moves.get((url, base))
        if stop is None:
            if coordinator.mount_job == "focus":
                from .focus import run as focus_run
                if focus_run.state.get("focuser") == number:
                    focus_run.stop.set()
                    return {"requested": True}
            if not await local_indi.get(url, base + "ismoving"):
                return {"requested": False}
        try:
            await local_indi.put(url, base + "halt")
        except ValueError as exc:
            raise HTTPException(502, str(exc)) from exc
        if stop is not None:
            stop.set()
    return {"requested": True}


class SerialPort(BaseModel):
    port: str = Field(min_length=1,max_length=350)
    baud: Literal[9600,19200,38400,57600,115200] | None = None


@router.put("/servers/{server}/devices/{kind}/{number}/serial")
async def configure_serial(server: int,kind: Literal["telescope","focuser","switch"],number: int,body: SerialPort):
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job or coordinator.pending_accessories:
            raise HTTPException(409,"Wait for hardware operations to finish before changing the serial port")
        try:
            await local_indi.put(server_url(server),f"/devices/{kind}/{number}/serialport",Port=body.port,Baud=body.baud)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
    return {"port":body.port}

class PowerState(BaseModel):
    bank: Literal["dc", "usb", "restore"]
    channel: str = Field(default="", max_length=64)
    enabled: bool


class PowerSettings(BaseModel):
    changes: list[PowerState] = Field(min_length=1, max_length=32)


@router.put("/servers/{server}/devices/switch/{number}/state")
async def update_power_state(server: int, number: int, body: PowerSettings | PowerState):
    from .guiding import guider
    async with coordinator.controls:
        if (coordinator.active or coordinator.video_cameras or coordinator.mount_job or coordinator.previews or guider.alive
                or not await coordinator.accessories_idle()):
            raise HTTPException(409, "Finish acquisition, focusing, and guiding before changing power outlets")
        url = server_url(server)
        base = f"/devices/switch/{number}/"
        try:
            changes = body.changes if isinstance(body, PowerSettings) else [body]
            keys = {(change.bank, change.channel) for change in changes}
            if len(keys) != len(changes):
                raise ValueError("Each power outlet can be changed only once per save")
            changes = sorted(changes, key=lambda change: (change.bank == "restore", not change.enabled))
            await local_indi.put(url, base + "powerstate", Changes=[
                (change.bank, change.channel, change.enabled) for change in changes
            ])
            return await local_indi.get(url, base + "powerstatus")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc


class MountSiteSync(BaseModel):
    latitude: float = Field(ge=-90,le=90)
    longitude: float = Field(ge=-180,le=180)
    elevation: float = Field(default=0,ge=-500,le=10000)
    timezone: str = Field(min_length=1,max_length=80)
    local_time: datetime | None = None
    apply_dst: bool = True


@router.get("/acquisition/mount/timezones")
def mount_timezones(local_time: datetime | None = None, apply_dst: bool = True):
    from zoneinfo import ZoneInfo, available_timezones

    now = datetime.now(timezone.utc)
    zones = []
    for name in sorted(available_timezones()|{"UTC"}):
        zone = ZoneInfo(name)
        local = now.astimezone(zone) if local_time is None else local_time.replace(tzinfo=zone)
        shift = local.utcoffset()
        if not apply_dst and local.dst():
            shift -= local.dst()
        minutes = round(shift.total_seconds()/60)
        sign = "+" if minutes>=0 else "−"
        hours,remainder = divmod(abs(minutes),60)
        zones.append({"id":name,"offset":f"GMT{sign}{hours:02d}:{remainder:02d}"})
    return zones


@router.get("/acquisition/mount/site/{server}/{number}")
async def read_mount_site(server: int, number: int):
    try:
        site = await local_indi.get(server_url(server),f"/devices/telescope/{number}/siteclock")
        site["longitude"] = (site["longitude"]+180)%360-180
        return site
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


def mount_sync_timestamp(zone_name: str, local_time: datetime | None, apply_dst: bool):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        zone = ZoneInfo(zone_name)
    except (ZoneInfoNotFoundError,ValueError) as exc:
        raise HTTPException(422,"Enter an IANA timezone, for example America/Costa_Rica") from exc
    if local_time is None:
        stamp = datetime.now(timezone.utc).astimezone(zone)
    else:
        if local_time.tzinfo is not None:
            raise HTTPException(422,"Enter the local time without an embedded UTC offset")
        stamp = local_time.replace(tzinfo=zone)
        converted = stamp.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        if apply_dst and (converted!=local_time or stamp.replace(fold=1).utcoffset()!=stamp.utcoffset()):
            raise HTTPException(422,"This local time is ambiguous or does not exist in the selected timezone")
    if not apply_dst and stamp.dst():
        standard = timezone(stamp.utcoffset()-stamp.dst())
        stamp = stamp.replace(tzinfo=standard) if local_time is not None else stamp.astimezone(standard)
    return stamp


@router.get("/acquisition/mount/clock")
def profile_mount_clock(zone_name: str, local_time: datetime | None = None, apply_dst: bool = True):
    stamp = mount_sync_timestamp(zone_name, local_time, apply_dst)
    return {"utc":stamp.astimezone(timezone.utc).isoformat(timespec="seconds"), "local":stamp.isoformat(timespec="seconds"),
            "offset":stamp.utcoffset().total_seconds()/3600}


@router.put("/acquisition/mount/site/{server}/{number}")
async def sync_mount_site(server: int, number: int, data: MountSiteSync):
    stamp = mount_sync_timestamp(data.timezone,data.local_time,data.apply_dst)
    utc = stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    offset = stamp.utcoffset().total_seconds()/3600
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job:
            raise HTTPException(409,"Wait for the current hardware operation to finish")
        try:
            await motion.require_idle_guider()
            url = server_url(server)
            base = f"/devices/telescope/{number}/"
            if not await local_indi.get(url,base+"connected") or await local_indi.get(url,base+"slewing"):
                raise ValueError("Connect an idle mount before syncing its location and time")
            await local_indi.put(url,base+"syncsite",latitude=data.latitude,longitude=data.longitude,
                                 elevation=data.elevation,utc=utc,offset=offset)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        with connection() as db:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('mount_synced_location',?)",
                       (json.dumps({"latitude": data.latitude, "longitude": data.longitude,
                                    "elevation": data.elevation}),))
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('mount_clock_zone',?)",
                       (json.dumps({"timezone": data.timezone, "apply_dst": data.apply_dst}),))
    return {"utc":utc+"Z","offset":offset,"timezone":data.timezone}


class MountState(BaseModel):
    action: Literal["tracking-on","tracking-off","unpark","park"]


@router.put("/servers/{server}/devices/telescope/{number}/state")
async def change_mount_state(server:int,number:int,body:MountState):
    async with coordinator.controls:
        if coordinator.mount_job:
            raise HTTPException(409,"Another operation is using the mount")
        url=server_url(server)
        path=f"/devices/telescope/{number}/"
        try:
            await motion.require_idle_guider()
            if await local_indi.get(url,path+"connected") is not True or await local_indi.get(url,path+"slewing") is not False:
                raise HTTPException(409,"Connect the mount and wait for it to stop slewing")
            if body.action in {"park","unpark"}:
                parked = body.action == "park"
                if await local_indi.get(url,path+"atpark") is not parked:
                    await local_indi.put(url,path+body.action)
                    for _ in range(240):
                        await asyncio.sleep(.5)
                        if (await local_indi.get(url,path+"atpark") is parked and await local_indi.get(url,path+"slewing") is False
                            and await local_indi.get(url,path+"parkbusy") is False):
                            break
                    else:
                        raise HTTPException(504,"Mount did not confirm park state. Check the mount before continuing.")
                return {"atpark":parked}
            if body.action=="tracking-on" and await local_indi.get(url,path+"atpark") is not False:
                raise HTTPException(409,"Unpark the mount before starting tracking")
            await local_indi.put(url,path+"tracking",Tracking=body.action=="tracking-on")
            return {"tracking":await local_indi.get(url,path+"tracking")}
        except ValueError as exc:
            raise HTTPException(502,str(exc)) from exc


class MountHoldCommand(BaseModel):
    direction: Literal["up", "down", "left", "right"]
    rate: str | None = Field(default=None, max_length=64)


MOUNT_HOLD_LEASE = 3


class MountHold:
    def __init__(self, url, base, direction, restore_guide_rate=None):
        self.url, self.base, self.direction = url, base, direction
        self.restore_guide_rate = restore_guide_rate
        self.id = uuid.uuid4().hex
        self.stop = asyncio.Event()
        self.error = None
        self.deadline = float("inf")
        self.task = None

    async def run(self):
        try:
            while not self.stop.is_set() and time.monotonic() < self.deadline:
                await asyncio.sleep(.05)
        finally:
            try:
                await local_indi.put(self.url, self.base + "manualmotion", Direction=self.direction, Start=False)
            except ValueError as exc:
                self.error = str(exc)
                try:
                    await local_indi.put(self.url, self.base + "abortslew")
                except ValueError:
                    logging.getLogger(__name__).exception("Could not stop manual mount movement")
            else:
                if self.restore_guide_rate is not None:
                    try:
                        await local_indi.put(self.url, self.base + "guiderate", Rate=self.restore_guide_rate)
                    except ValueError as exc:
                        self.error = f"Mount stopped, but the original guide rate could not be restored: {exc}"
            finally:
                coordinator.manual_hold = None
                coordinator.mount_job = None


@router.post("/acquisition/mount/hold/{server}/{number}")
async def start_mount_hold(server: int, number: int, body: MountHoldCommand):
    url, base = server_url(server), f"/devices/telescope/{number}/"
    async with coordinator.controls:
        if coordinator.mount_job:
            raise HTTPException(409, "Another operation is using the mount")
        try:
            if await local_indi.get(url, base + "connected") is not True:
                raise ValueError("Connect the mount first")
            if await local_indi.get(url, base + "canpark") and await local_indi.get(url, base + "atpark"):
                raise ValueError("Unpark the mount first")
            if await local_indi.get(url, base + "slewing"):
                raise ValueError("Wait for the mount to stop slewing")
            await motion.require_idle_guider()
            controls = await local_indi.get(url, base + "motioncontrols")
            if body.direction not in controls["directions"]:
                raise ValueError("The mount does not support movement in that direction")
            restore_rate = None
            if body.rate is not None:
                if body.rate in controls.get("guide_linked_slew_rates", []):
                    restore_rate = controls.get("guide_rate")
                await local_indi.put(url, base + "manualrate", Rate=body.rate)
            coordinator.mount_job = "manual-hold"
            hold = coordinator.manual_hold = MountHold(url, base, body.direction, restore_rate)
            try:
                await local_indi.put(url, base + "manualmotion", Direction=body.direction, Start=True)
            except BaseException:
                hold.stop.set()
                raise
            finally:
                hold.deadline = time.monotonic() + MOUNT_HOLD_LEASE
                hold.task = asyncio.create_task(hold.run())
            return {"id": hold.id}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.put("/acquisition/mount/hold/{token}/{action}")
async def update_mount_hold(token: str, action: Literal["keep", "stop"]):
    hold = coordinator.manual_hold
    if hold is None or hold.id != token:
        if action == "stop":
            return {"active": False}
        raise HTTPException(409, "Manual mount movement has ended")
    if action == "stop":
        hold.stop.set()
        await asyncio.shield(hold.task)
        if hold.error:
            raise HTTPException(502, hold.error + ". Check the mount before continuing.")
        return {"active": False}
    if hold.stop.is_set() or time.monotonic() >= hold.deadline:
        raise HTTPException(409, "Manual mount movement has ended")
    hold.deadline = time.monotonic() + MOUNT_HOLD_LEASE
    return {"active": True}


@router.put("/acquisition/mount/home/{server}/{number}")
async def goto_home(server: int, number: int):
    url, base = server_url(server), f"/devices/telescope/{number}/"
    stop = asyncio.Event()
    async with coordinator.controls:
        if coordinator.mount_job:
            raise HTTPException(409, "Another operation is using the mount")
        try:
            if await local_indi.get(url, base + "connected") is not True or await local_indi.get(url, base + "slewing"):
                raise ValueError("Connect the mount and wait for slewing to finish")
            if await local_indi.get(url, base + "canpark") and await local_indi.get(url, base + "atpark"):
                raise ValueError("Unpark the mount first")
            if not (await local_indi.get(url, base + "motioncontrols"))["can_go_home"]:
                raise ValueError("The mount does not support GoTo Home")
            await motion.require_idle_guider()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        coordinator.mount_job = "manual-home"
        coordinator.manual_slew = (server, number, stop)
    try:
        await local_indi.put(url, base + "gohome", Stop=stop)
        return {"at_home": True}
    except (ValueError, asyncio.CancelledError) as exc:
        with suppress(ValueError):
            await local_indi.put(url, base + "abortslew")
        if isinstance(exc, asyncio.CancelledError):
            raise
        raise HTTPException(409 if stop.is_set() else 422, str(exc)) from exc
    finally:
        coordinator.manual_slew = None
        coordinator.mount_job = None


class TrackingMode(BaseModel):
    mode: Literal["sidereal", "lunar", "solar"]


class GuidingRate(BaseModel):
    rate: float = Field(ge=0, allow_inf_nan=False)


async def set_mount_setting(server, number, member, **params):
    url, base = server_url(server), f"/devices/telescope/{number}/"
    async with coordinator.controls:
        if coordinator.mount_job:
            raise HTTPException(409, "Another operation is using the mount")
        try:
            await motion.require_idle_guider()
            if await local_indi.get(url, base + "connected") is not True or await local_indi.get(url, base + "slewing"):
                raise ValueError("Connect the mount and wait for slewing to finish")
            await local_indi.put(url, base + member, **params)
            controls = await local_indi.get(url, base + "motioncontrols")
            if member == "guiderate":
                with connection() as db:
                    db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                               (f"mount_guide_rate:{number}", str(params["Rate"])))
            return controls
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.put("/acquisition/mount/rate/{server}/{number}/tracking")
async def set_tracking_mode(server: int, number: int, body: TrackingMode):
    return await set_mount_setting(server, number, "trackingmode", Mode=body.mode)


@router.put("/acquisition/mount/rate/{server}/{number}/guiding")
async def set_guiding_rate(server: int, number: int, body: GuidingRate):
    return await set_mount_setting(server, number, "guiderate", Rate=body.rate)


class GoTo(BaseModel):
    mount: motion.MountConfig
    target: motion.Pointing


@router.put("/acquisition/mount/goto")
async def goto_mount(body: GoTo):
    return await run_manual_motion(body.mount,lambda mount:body.target.sky(),check_altitude=True)


class CenterFrame(GoTo):
    recenter: bool = False
    camera: int = Field(ge=1)
    camera_server: int = Field(ge=1)


@router.put("/acquisition/mount/center-frame")
async def center_frame(body: CenterFrame):
    if not shutil.which("solve-field"):
        raise HTTPException(503,"Centering requires Astrometry.net")
    camera = Camera(server_url(body.camera_server),body.camera)

    async def center(mount, stop):
        if await camera.read("connected") is not True or await camera.read("camerastate") != 0:
            raise ValueError("Connect an idle main camera for centering")
        await motion.center(camera,mount,body.target,stop,manual_motion_update,
                            **({"reframe": True} if body.recenter else {}))

    return await run_manual_motion(body.mount,lambda mount:body.target.sky(),center=center,check_altitude=True)


class Nudge(BaseModel):
    mount: motion.MountConfig
    direction: Literal["up","down","left","right"]
    arcminutes: float = Field(ge=1, le=30)


@router.put("/acquisition/mount/nudge")
async def nudge_mount(body: Nudge):
    import astropy.units as u
    from astropy.time import Time

    async def target(mount):
        current = mount.from_driver(*(await mount.current()), Time.now())
        position_angle = {"up":0,"left":90,"down":180,"right":270}[body.direction]
        return current.directional_offset_by(position_angle*u.deg,body.arcminutes*u.arcmin)
    return await run_manual_motion(body.mount,target)


manual_motion_status = {}

def manual_motion_update(name, detail=None, ends=None):
    manual_motion_status.update(state=name, detail=detail, ends=ends, updated_at=time.time())
    import logging
    logging.getLogger(__name__).info("Manual mount operation: %s %s", name, detail or "")


@router.get("/acquisition/mount/progress")
def mount_progress():
    from .astronomy import solver_progress
    return {"mount": manual_motion_status if coordinator.manual_slew else None,
            "solver": solver_progress()}


async def run_manual_motion(config,target,*,center=None,check_altitude=False):
    url = server_url(config.server_id)
    stop = asyncio.Event()
    async with coordinator.controls:
        if coordinator.mount_job:
            raise HTTPException(409, "Another operation is using the mount")
        coordinator.mount_job = "manual-goto"
        coordinator.manual_slew = (config.server_id, config.number, stop)
        manual_motion_update("PREPARING", "Checking mount and camera")
    try:
        config.identity = await motion.identity(url, "telescope", config.number)
        mount = motion.Mount(url, config)
        await mount.preflight()
        destination = target(mount)
        if asyncio.iscoroutine(destination):
            destination = await destination
        if check_altitude:
            await mount.check_target_altitude(destination)
        if center:
            await center(mount,stop)
        else:
            manual_motion_update("SLEWING", "Moving to target")
            await mount.slew(destination,stop)
        ra, dec = await mount.current()
        return {"ra_hours": ra, "dec_degrees": dec}
    except Cancelled as exc:
        raise HTTPException(409, "GoTo aborted") from exc
    except (ValueError, httpx.HTTPError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        coordinator.manual_slew = None
        coordinator.mount_job = None
        manual_motion_status.clear()


@router.post("/acquisition/mount/abort")
async def abort_mount():
    if coordinator.manual_hold:
        coordinator.manual_hold.stop.set()
        return {"aborting": True}
    running = coordinator.manual_slew
    if running is not None:
        running[2].set()
        return {"aborting": True}
    if coordinator.mount_job in coordinator.active:
        coordinator.active[coordinator.mount_job][2].set()
        return {"aborting": True}
    raise HTTPException(409, "AstroApp has no active GoTo or mount workflow")


@router.get("/quick-preview")
def quick_previews():
    return sorted((frame[0] for frame in coordinator.quick_frames.values()),key=lambda item:item["created_at"],reverse=True)


def quick_frame(job):
    for frame in coordinator.quick_frames.values():
        if frame[0]["job_id"]==job:
            return frame
    raise HTTPException(404,"Preview is no longer available. Take another preview exposure.")


@router.get("/quick-preview/{job}/1/jpeg")
def quick_jpeg(job: str):
    return Response(quick_frame(job)[1],media_type="image/jpeg")


@router.get("/quick-preview/{job}/1/histogram")
def quick_histogram(job: str):
    return quick_frame(job)[3]


@router.post("/acquisition/preview/{job}/solve")
async def solve_quick_preview(job: str, target: motion.Pointing):
    import tempfile
    from .astronomy import Solve, solve_path
    metadata, _, pixels, _ = quick_frame(job)
    with tempfile.TemporaryDirectory(prefix="astroapp-preview-solve-") as temporary:
        path=Path(temporary)/"preview.fits"
        image=pixels if pixels.ndim==2 else pixels.mean(axis=-1)
        frame_metadata = metadata["metadata"]
        await asyncio.to_thread(write_fits_atomic,path,image,frame_metadata)
        focal, pitch, binning = (frame_metadata.get(key) for key in ("FOCALLEN","XPIXSZ","XBINNING"))
        scale = 206.265*pitch*binning/focal if focal and pitch and binning else None
        return await solve_path(path,Solve(job=job,sequence=1,coordinates=target.model_dump(),radius=12,scale=scale,narrowband=(await motion.active_solve_configuration(local_indi.URL))[0].narrowband))


class CoolingRequest(BaseModel):
    enabled: bool | None = None
    temperature: float | None = Field(default=None, ge=-15, le=30, allow_inf_nan=False)

    @model_validator(mode="after")
    def require_action(self):
        if self.enabled is None and self.temperature is None:
            raise ValueError("Select a cooler action or temperature")
        return self


@router.put("/servers/{server}/devices/camera/{number}/cooling")
async def camera_cooling(server: int, number: int, body: CoolingRequest):
    url = server_url(server)
    camera = Camera(url, number)
    async with coordinator.controls:
        from .focus import run as focus_run
        if coordinator.mount_job=="focus" and focus_run.state.get("camera")==number:
            raise HTTPException(409,"Stop the focus session before changing camera settings")
        try:
            if any(endpoint == (url, number) for _, endpoint, _, _ in coordinator.active.values()):
                raise HTTPException(409, "Wait for the camera acquisition to finish")
            if not await camera.read("connected"):
                raise HTTPException(409, "Connect the camera first")
            if body.temperature is not None:
                if not await camera.read("cansetccdtemperature", optional=True):
                    raise HTTPException(409, "The camera does not expose a cooling setpoint")
                if body.enabled is True or await camera.read("cooleron", optional=True) is True:
                    await camera.write("setccdtemperature", SetCCDTemperature=body.temperature)
                    return {"message": "Cooling setpoint updated."}
                # Some drivers start the cooler when sent a temperature.
                # Stage the target until the operator explicitly turns cooling on.
                camera.save_setpoint(body.temperature)
                with connection() as db:
                    db.execute("INSERT OR IGNORE INTO app_metadata VALUES(?, '0')", (f"cooler_enabled:{number}",))
                return {"message": "Setpoint saved. It will be used when the cooler is turned on."}
            if not await camera.read("canswitchcooler", optional=True):
                raise HTTPException(409, "The camera does not expose a cooler switch")
            await camera.write("cooleron", CoolerOn=body.enabled)
            with connection() as db:
                db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                           (f"cooler_enabled:{number}", "1" if body.enabled else "0"))
            if (body.enabled and await camera.read("cansetccdtemperature", optional=True)
                    and (setpoint := camera.saved_setpoint()) is not None):
                await camera.write("setccdtemperature", SetCCDTemperature=setpoint)
        except (ValueError,httpx.HTTPError) as exc:
            raise HTTPException(502,str(exc)) from exc
    return {"message": "Cooler turned on." if body.enabled else "Cooler turned off."}


class CameraSettings(BaseModel):
    gain: int | None = Field(default=None, ge=0)
    offset: int | None = Field(default=None, ge=0)
    auto_white_balance: bool | None = None
    antidew: bool | None = None


@router.put("/servers/{server}/devices/camera/{number}/camera-settings")
async def set_camera_settings(server: int, number: int, data: CameraSettings):
    url = server_url(server)
    camera = Camera(url, number)
    changes = data.model_dump(exclude_none=True)
    if not changes:
        raise HTTPException(422, "Select a camera setting")
    if set(changes)=={"auto_white_balance"}:
        if not await camera.read("connected"):
            raise HTTPException(409,"Connect the camera first")
        set_preview_white_balance(number,data.auto_white_balance)
        return {"submitted":changes}
    async with coordinator.controls:
        if (url,number) in coordinator.video_cameras:
            raise HTTPException(409,"Stop video capture before changing its camera settings")
        from .focus import run as focus_run
        if coordinator.mount_job=="focus" and focus_run.state.get("camera")==number:
            raise HTTPException(409,"Stop the focus session before changing camera settings")
        from .guiding import guider
        if guider.camera == number:
            raise HTTPException(409,"Stop the guide camera before changing hardware settings")
        try:
            if any(endpoint == (url, number) for _, endpoint, _, _ in coordinator.active.values()):
                raise HTTPException(409, "Wait for camera acquisition to finish")
            if not await camera.read("connected") or await camera.read("camerastate") != 0:
                raise HTTPException(409, "Connect the camera and wait until it is idle")
            for setting in changes:
                if setting == "gain" and dslr.device_is_dslr(number):
                    if changes[setting] not in (await camera.read("isochoices", optional=True) or []):
                        raise ValueError("The camera does not report the requested ISO")
                elif await camera.read(setting, optional=True) is None:
                    raise ValueError(f"The camera does not report {setting}")
            for setting, value in changes.items():
                await camera.write(setting, **{("Enabled" if setting in {"auto_white_balance","antidew"} else setting.capitalize()): value})
        except (ValueError,httpx.HTTPError) as exc:
            raise HTTPException(502,str(exc)) from exc
    return {"submitted":changes}
