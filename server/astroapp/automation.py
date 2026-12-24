"""Unattended operation: safety stop, restart recovery, phone alerts and database upkeep."""
import asyncio
import json
import logging
import os
import shutil
import socket
import time
from collections import deque
from contextlib import suppress
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import local_indi, security
from .database import connection
from .diagnostic_trace import administrator

router = APIRouter(prefix="/api/automation", dependencies=[Depends(security.require_session)])
log = logging.getLogger("uvicorn.error")

INTERRUPTED = "Interrupted by a restart. Check the equipment, then resume."
# States in which a job was doing something when the server stopped.
RUNNING = ("PREPARING", "EXPOSING", "DOWNLOADING", "SLEWING", "PLATE_SOLVING", "FINISHING", "MERIDIAN_FLIP", "FOCUSING")
# A longer gap can mean daylight, moved equipment or a lost mount position.
RESUME_WINDOW = 20*60
RESUME_PATIENCE = 180
ALERT_AGE = 6*3600


class Settings(BaseModel):
    resume_after_restart: bool = False
    safety_enabled: bool = False
    safety_action: Literal["stop", "home", "park"] = "park"
    voltage_minimum: float | None = Field(default=None, gt=0, le=60)
    confirm_seconds: int = Field(default=60, ge=10, le=900)
    apply_filter_offsets: bool = False
    alerts_enabled: bool = False
    alert_local: bool = True
    alert_server: str = Field(default="https://ntfy.sh", max_length=200, pattern=r"^https?://[^\s/?#@]+/?$")
    alert_topic: str = Field(default="", max_length=64, pattern=r"^[A-Za-z0-9_-]*$")
    alert_completed: bool = True
    keep_guide_days: int = Field(default=0, ge=0, le=3650)


def load():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='automation'").fetchone()
    if row:
        with suppress(ValueError):
            return Settings.model_validate_json(row[0])
    return Settings()


class Watch:
    """Live state of the background checks. Nothing here is persisted."""

    def __init__(self):
        self.alerts = deque(maxlen=50)
        self.recent = {}
        self.alert_error = ""
        self.unsafe_since = None
        self.tripped = ""
        self.reasons = []
        self.sources = []
        self.seen = {}
        self.task = None


watch = Watch()


# Alerts -----------------------------------------------------------------
def notify(title, message, *, key=None, every=600):
    """Queue a phone alert. Safe to call from any thread. Never raises."""
    now = time.time()
    if key is not None:
        if now-watch.recent.get(key, 0) < every:
            return
        watch.recent[key] = now
    watch.alerts.append((now, title, message))


def job_finished(job, name, detail):
    if name not in {"COMPLETED", "FAILED"}:
        return
    with connection() as db:
        row = db.execute("SELECT target,plan FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
    if row is None or json.loads(row["plan"]).get("preview"):
        return
    if name == "FAILED":
        notify(f"{row['target']}: imaging failed", detail or "Open AstroApp for details")
    elif load().alert_completed:
        notify(f"{row['target']}: imaging finished", "All frames are saved")


def local_server():
    """The private ntfy server installed by install-alerts.sh."""
    return os.environ.get("ASTROAPP_ALERT_SERVER", "http://127.0.0.1:2586")


async def post(settings, title, message):
    # A proxy meant for the internet must not receive messages for this server.
    async with httpx.AsyncClient(timeout=15, trust_env=not settings.alert_local) as client:
        response = await client.post(local_server() if settings.alert_local else settings.alert_server, json={
            "topic": settings.alert_topic, "title": title[:200], "message": message[:1000]})
        response.raise_for_status()


async def deliver():
    settings = load()
    if not settings.alerts_enabled or not settings.alert_topic:
        watch.alerts.clear()
        return
    while watch.alerts:
        created, title, message = watch.alerts[0]
        if time.time()-created < ALERT_AGE:
            try:
                await post(settings, title, message)
                watch.alert_error = ""
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                # Usually no internet, or the private server is restarting. Keep the alert for the next attempt.
                watch.alert_error = f"The last alert was not delivered: {type(exc).__name__}"
                return
        with suppress(IndexError):
            if watch.alerts[0][0] == created:
                watch.alerts.popleft()


# Safety -----------------------------------------------------------------
async def conditions(settings):
    """Return (reasons to stop, readings used, problems reading a known source)."""
    reasons, sources, missing = [], [], []
    try:
        devices = await local_indi.devices(local_indi.URL)
    except ValueError:
        return [], [], ["equipment service"] if watch.seen else []
    present = set()
    for entry in devices:
        kind, number, name = entry["DeviceType"], entry["DeviceNumber"], entry["DeviceName"]
        if not entry["Connected"] or kind not in {"safetymonitor", "switch"}:
            continue
        base = f"/devices/{kind}/{number}/"
        try:
            if kind == "safetymonitor":
                safe = await local_indi.get(local_indi.URL, base+"issafe")
                sources.append(f"{name}: {'safe' if safe else 'unsafe'}")
                present.add(name)
                if not safe:
                    reasons.append(f"{name} reports unsafe conditions")
            elif settings.voltage_minimum is not None:
                volts = (await local_indi.get(local_indi.URL, base+"powerstatus")).get("voltage")
                if volts is None:
                    continue
                sources.append(f"{name}: {volts:.1f} V")
                present.add(name)
                if volts < settings.voltage_minimum:
                    reasons.append(f"{name} is at {volts:.1f} V")
        except ValueError:
            continue
    missing = [name for name in watch.seen if name not in present]
    watch.seen.update(dict.fromkeys(present, True))
    return reasons, sources, missing


async def check_safety(settings, clock=time.monotonic):
    if not settings.safety_enabled:
        watch.unsafe_since, watch.tripped, watch.reasons, watch.sources = None, "", [], []
        watch.seen.clear()
        return
    watch.reasons, watch.sources, missing = await conditions(settings)
    if missing:
        # A USB dropout is not weather, so report it without moving the mount.
        notify("Safety reading lost", f"No reading from {', '.join(missing)}", key="safety-missing", every=3600)
    if not watch.reasons:
        watch.unsafe_since = None
        if watch.tripped:
            watch.tripped = ""
            notify("Conditions are safe again", "Paused plans wait until you resume them")
        return
    watch.unsafe_since = watch.unsafe_since or clock()
    if not watch.tripped and clock()-watch.unsafe_since >= settings.confirm_seconds:
        watch.tripped = "; ".join(watch.reasons)
        notify("Safety stop", watch.tripped)
        # Run apart from the loop so alerts go out while the mount moves.
        watch.task = asyncio.create_task(safety_stop(settings, watch.tripped))


async def safety_stop(settings, reason):
    """Stop all work, keep unfinished plans paused, then move the mount to safety."""
    from . import acquisition, focus, video
    from .guiding import guider
    coordinator = acquisition.coordinator
    log.warning("Safety stop: %s", reason)
    detail = f"Paused by the safety stop: {reason}"
    with connection() as db:
        db.execute("UPDATE acquisition_jobs SET state='PAUSED',detail=? WHERE state='SCHEDULED'", (detail,))
    running = list(coordinator.active)
    for _, _, stop, _ in list(coordinator.active.values()):
        stop.set()
    if video.run.stop:
        video.run.stop.set()
    if coordinator.mount_job == "focus":
        focus.run.stop.set()
    if coordinator.manual_slew is not None:
        coordinator.manual_slew[2].set()
    if coordinator.manual_hold is not None:
        coordinator.manual_hold.stop.set()
    await video.stop_lock()
    if guider.alive:
        await guider.stop_capture()
    deadline = time.monotonic()+120
    while (coordinator.active or coordinator.mount_job) and time.monotonic() < deadline:
        await asyncio.sleep(.25)
    pause_jobs(running, detail)
    if settings.safety_action == "stop":
        return
    try:
        async with coordinator.controls:
            if coordinator.active or coordinator.mount_job:
                raise ValueError("another operation did not release the mount")
            mounts = [entry["DeviceNumber"] for entry in await local_indi.devices(local_indi.URL)
                      if entry["DeviceType"] == "telescope" and entry["Connected"]]
            coordinator.mount_job = "safety-stop"
            try:
                for number in mounts:
                    base = f"/devices/telescope/{number}/"
                    if settings.safety_action == "park" and await local_indi.get(local_indi.URL, base+"canpark"):
                        await acquisition.park_mount(local_indi.URL, base)
                    else:
                        await local_indi.put(local_indi.URL, base+"gohome", Stop=asyncio.Event())
                        if await local_indi.get(local_indi.URL, base+"tracking"):
                            await local_indi.put(local_indi.URL, base+"tracking", Tracking=False)
            except ValueError:
                # Parking failed or is unsupported. At least stop following the sky.
                for number in mounts:
                    with suppress(ValueError):
                        await local_indi.put(local_indi.URL, f"/devices/telescope/{number}/tracking", Tracking=False)
                raise
            finally:
                coordinator.mount_job = None
        if mounts:
            notify("Mount is safe", "Parked" if settings.safety_action == "park" else "At home with tracking off")
    except Exception as exc:
        log.exception("Safety stop could not secure the mount")
        notify("Check the mount now", f"The safety stop could not move it: {exc}")


# Restart recovery -------------------------------------------------------
def resumable(plan):
    # Side by Side cameras must restart on the same frame, which a restart cannot promise.
    return not (plan.get("preview") or plan.get("polar") or plan.get("cohort"))


def pause_jobs(jobs, detail):
    """Turn jobs stopped from outside into paused ones. Saved frames are kept and skipped."""
    with connection() as db:
        for job in jobs:
            row = db.execute("SELECT state,plan FROM acquisition_jobs WHERE id=?", (job,)).fetchone()
            if row and row["state"] in {*RUNNING, "ABORTED"} and resumable(json.loads(row["plan"])):
                db.execute("UPDATE acquisition_jobs SET state='PAUSED',detail=?,exposure_ends=NULL WHERE id=?",
                           (detail, job))


def recover_interrupted(db):
    """Called once at startup, before any job runs."""
    marks = ",".join("?"*len(RUNNING))
    for row in db.execute(f"SELECT id,plan FROM acquisition_jobs WHERE state IN ({marks})", RUNNING).fetchall():  # noqa: S608
        paused = resumable(json.loads(row["plan"]))
        db.execute("UPDATE acquisition_jobs SET state=?,detail=?,exposure_ends=NULL WHERE id=?",
                   ("PAUSED", INTERRUPTED, row["id"]) if paused else
                   ("FAILED", "Interrupted by server restart; verify physical camera state", row["id"]))


def boot_id():
    with suppress(OSError):
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    return ""


def heartbeat():
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('last_alive',?)", (str(time.time()),))
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('last_boot_id',?)", (boot_id(),))


def interruption():
    """Interrupted jobs and how long the server was away."""
    with connection() as db:
        jobs = db.execute("SELECT id,target,plan FROM acquisition_jobs WHERE state='PAUSED' AND detail=?",
                          (INTERRUPTED,)).fetchall()
        row = db.execute("SELECT value FROM app_metadata WHERE key='last_alive'").fetchone()
        previous_boot = db.execute("SELECT value FROM app_metadata WHERE key='last_boot_id'").fetchone()
    current_boot = boot_id()
    away = time.time()-float(row[0]) if row and previous_boot and current_boot and previous_boot[0] == current_boot else float("inf")
    return jobs, away if away >= 0 else float("inf")


async def equipment_kept(plan):
    """True when the drivers held their connections, so the mount still knows where it points."""
    camera = f"/devices/camera/{plan['camera']}/"
    checks = [(camera+"connected", True), (camera+"camerastate", 0)]
    if plan.get("mount"):
        mount = f"/devices/telescope/{plan['mount']['number']}/"
        checks += [(mount+"connected", True), (mount+"slewing", False)]
        if await local_indi.get(local_indi.URL, mount+"canpark"):
            checks.append((mount+"atpark", False))
    for path, expected in checks:
        if await local_indi.get(local_indi.URL, path) != expected:
            return False
    return True


async def resume_interrupted(jobs, away, sleep=asyncio.sleep):
    if not jobs:
        return
    names = ", ".join(row["target"] for row in jobs)
    if not load().resume_after_restart or away > RESUME_WINDOW:
        notify("Imaging paused by a restart", f"{names}. Check the equipment, then resume in AstroApp")
        return
    deadline = time.monotonic()+RESUME_PATIENCE
    waiting = {row["id"]: row for row in jobs}
    while waiting and time.monotonic() < deadline:
        for ident, row in list(waiting.items()):
            with suppress(ValueError):
                if await equipment_kept(json.loads(row["plan"])):
                    with connection() as db:
                        db.execute("""UPDATE acquisition_jobs SET state='SCHEDULED',detail='Resumed after a restart'
                                      WHERE id=? AND state='PAUSED' AND detail=?""", (ident, INTERRUPTED))
                    del waiting[ident]
                    notify(f"{row['target']}: imaging resumed", "The server restarted and continued the plan")
        if waiting:
            await sleep(5)
    if waiting:
        names = ", ".join(row["target"] for row in waiting.values())
        notify("Imaging needs you", f"{names} stayed paused after a restart because the equipment disconnected")


# Upkeep -----------------------------------------------------------------
def prune_guide_samples(days):
    """Remove old per-frame guiding measurements in small steps. Sessions and events stay."""
    if not days:
        return 0
    removed, cutoff = 0, time.time()-days*86400
    while True:
        with connection() as db:
            count = db.execute("DELETE FROM guide_samples WHERE id IN "
                               "(SELECT id FROM guide_samples WHERE utc<? LIMIT 5000)", (cutoff,)).rowcount
        removed += count
        if count < 5000:
            return removed


def check_disk():
    from . import acquisition
    import os
    root = acquisition.roots()[0]
    if not root.exists():
        return
    minimum = float(os.environ.get("ASTROAPP_MIN_FREE_GB", "20"))
    free = shutil.disk_usage(root).free/1024**3
    if free < minimum*1.5:
        notify("Image storage is almost full", f"{free:.0f} GB free. Imaging stops at {minimum:g} GB",
               key="disk", every=6*3600)


async def run():
    """Background loop. One failed check must not stop the others."""
    jobs, away = await asyncio.to_thread(interruption)
    recovery = asyncio.create_task(resume_interrupted(jobs, away))
    due = {"safety": 0., "alerts": 0., "alive": 0., "disk": 0., "prune": time.monotonic()+300}
    try:
        while True:
            now = time.monotonic()
            for name, every, work in (
                    ("alive", 60, lambda: asyncio.to_thread(heartbeat)),
                    ("safety", 10, lambda: check_safety(load())),
                    ("alerts", 15, deliver),
                    ("disk", 300, lambda: asyncio.to_thread(check_disk)),
                    ("prune", 86400, lambda: asyncio.to_thread(prune_guide_samples, load().keep_guide_days))):
                if now >= due[name]:
                    due[name] = now+every
                    try:
                        await work()
                    except Exception:
                        log.exception("Automation check failed: %s", name)
            await asyncio.sleep(1)
    finally:
        recovery.cancel()
        with suppress(asyncio.CancelledError):
            await recovery


# API ---------------------------------------------------------------------
def describe(settings, *, private):
    result = settings.model_dump()
    if not private:
        result["alert_topic"] = ""
    return {"settings": result, "safety": {"sources": watch.sources, "reasons": watch.reasons, "tripped": watch.tripped},
            "alert_error": watch.alert_error}


@router.get("/alert-service", dependencies=[Depends(security.require_session)])
async def alert_service():
    """Whether the private ntfy server answers, and the address phones use on Wi-Fi and the hotspot."""
    running = False
    with suppress(httpx.HTTPError, ValueError):
        async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
            running = (await client.get(f"{local_server()}/v1/health")).json().get("healthy") is True
    return {"running": running, "host": f"{socket.gethostname().split('.')[0].lower()}.local:2586", "hotspot": "10.42.0.1:2586"}


@router.get("")
def status(digest=Depends(security.require_session)):
    account = security.session(digest)
    return describe(load(), private=bool(account and account["role"] == "administrator"))


@router.put("", dependencies=[Depends(administrator)])
def save(body: Settings):
    if body.alerts_enabled and len(body.alert_topic) < 8:
        raise HTTPException(422, "Choose an alert topic with at least 8 characters. Anyone who knows it can read your alerts")
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('automation',?)", (body.model_dump_json(),))
    return describe(body, private=True)


@router.post("/test-alert", dependencies=[Depends(administrator)])
async def test_alert():
    settings = load()
    if not settings.alerts_enabled or not settings.alert_topic:
        raise HTTPException(409, "Turn on phone alerts and save first")
    try:
        await post(settings, "AstroApp test", "Phone alerts work")
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise HTTPException(502, "The alert service on this server did not answer. Install or repair it with sudo bash ./install-alerts.sh"
                            if settings.alert_local else
                            "The alert server could not be reached. Check the internet connection and address") from exc
    return {"sent": True}
