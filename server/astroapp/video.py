"""Server-owned INDI video acquisition and solar-system pointing."""
import asyncio
from contextlib import ExitStack, asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import logging
import math
import os
from pathlib import Path
import secrets
import shutil
import time
from typing import Literal
import uuid

from astropy.coordinates import SkyCoord, TETE, get_body
from astropy.time import Time
import astropy.units as u
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from . import acquisition as acq, local_indi as indi, mount_workflows as motion, security
from .video_ser import COLORS, SerWriter
from .video_tracking import PlanetaryTracker, TargetLost, luminance

router = APIRouter(prefix="/api/video", dependencies=[Depends(security.require_session)])
Mode = Literal["planetary", "lunar", "solar"]
Body = Literal["mercury", "venus", "mars", "jupiter", "saturn", "uranus", "neptune", "moon", "sun"]
Method = Literal["planet", "disk", "partial", "feature", "prominence"]
RATES = {"planetary": "sidereal", "lunar": "lunar", "solar": "solar"}
SOLAR_PERMITS = {}


class Selection(BaseModel):
    mode: Mode
    target: Body
    method: Method
    solar_permit: str | None = None

    def verify(self, digest):
        options = {"planetary": {"planet"}, "lunar": {"disk", "partial", "feature"},
                   "solar": {"disk", "partial", "prominence"}}
        target_mode = {"moon": "lunar", "sun": "solar"}.get(self.target, "planetary")
        if self.mode != target_mode or self.method not in options[self.mode]:
            raise ValueError("Select a target and tracking method for this video mode")
        require_solar(self.mode, self.solar_permit, digest)


def require_solar(mode, permit, digest):
    if mode == "solar" and (not permit or SOLAR_PERMITS.get(permit, (None, 0))[0] != digest
                            or SOLAR_PERMITS[permit][1] <= time.monotonic()):
        raise ValueError("Acknowledge the front-aperture solar filter warning first")


@router.post("/solar/acknowledge")
async def solar_acknowledge(digest=Depends(security.require_session)):
    now = time.monotonic()
    for token, (owner, expires) in list(SOLAR_PERMITS.items()):
        if owner == digest or expires <= now:
            del SOLAR_PERMITS[token]
    permit = secrets.token_urlsafe(24)
    SOLAR_PERMITS[permit] = (digest, now+7200)
    return {"permit": permit}


class RateRequest(BaseModel):
    mode: Mode
    server: int = Field(ge=1)
    mount: int = Field(ge=1)
    solar_permit: str | None = None


class MountTrackingManager:
    @staticmethod
    async def change(url, number, mode):
        base = f"/devices/telescope/{number}/"
        state = await indi.get(url, base+"motioncontrols")
        desired = RATES[mode]
        if desired not in state["tracking_modes"]:
            return {"mode": state["tracking_mode"], "warning": f"The mount does not offer {desired} tracking."}
        await indi.put(url, base+"trackingmode", Mode=desired)
        state = await indi.get(url, base+"motioncontrols")
        if state["tracking_mode"] != desired:
            raise ValueError("The mount has not confirmed the requested tracking rate")
        return {"mode": state["tracking_mode"], "warning": ""}


@router.post("/tracking")
async def set_tracking(body: RateRequest, digest=Depends(security.require_session)):
    require_solar_http(body.mode, body.solar_permit, digest)
    try:
        async with acq.coordinator.controls:
            await check_idle()
            url = acq.server_url(body.server)
            if not await indi.get(url, f"/devices/telescope/{body.mount}/connected"):
                raise ValueError("Mount disconnected")
            return await MountTrackingManager.change(url, body.mount, body.mode)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


def require_solar_http(mode, permit, digest):
    try:
        require_solar(mode, permit, digest)
    except ValueError as exc:
        raise HTTPException(403, str(exc)) from exc


class ROI(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=8)
    height: int = Field(ge=2)

    def values(self):
        return dict(zip(("X", "Y", "WIDTH", "HEIGHT"), (self.x, self.y, self.width, self.height)))


class CameraRequest(Selection):
    server: int = Field(ge=1)
    camera: int = Field(ge=1)
    exposure_ms: float = Field(gt=0, le=1000)
    gain: int | None = Field(default=None, ge=0)
    roi: ROI | None = None
    track_roi: bool = False
    focal_length: float | None = Field(default=None, gt=0, le=20000)
    mount: motion.MountConfig | None = None
    bit_depth: Literal[8, 16] = 8
    feature_x: float | None = Field(default=None, ge=0)
    feature_y: float | None = Field(default=None, ge=0)


class RecordingRequest(CameraRequest):
    seconds: int | None = Field(default=None, ge=1, le=3600)


class CenterRequest(CameraRequest):
    camera: int | None = Field(default=None, ge=1)
    center: bool = False
    angle: float = Field(default=0, ge=-360, le=360)
    mirrored: bool = False
    tolerance: float = Field(default=10, ge=2, le=100)


async def check_idle():
    from .guiding import guider
    if (acq.coordinator.active or acq.coordinator.mount_job or acq.coordinator.previews
            or guider.alive or not await acq.coordinator.accessories_idle()):
        raise ValueError("Finish the current acquisition, mount operation or guiding session first")


@asynccontextmanager
async def reserve(owner):
    async with acq.coordinator.controls:
        await check_idle()
        acq.coordinator.mount_job = owner
    try:
        yield
    finally:
        acq.coordinator.mount_job = None


class CameraROIController:
    def __init__(self, server, number):
        self.url = acq.server_url(server)
        self.backend, self.device, _, _ = indi.selected(self.url, f"/devices/camera/{number}/connected")
        if not indi.device_connected(self.device):
            raise ValueError("Connect the video camera first")
        self.name = self.device.devicename
        self.capable = "STREAM_ON" in indi.writable_vector(self.device, "CCD_VIDEO_STREAM")
        self.width = int(indi.number(self.device, "CCD_INFO", "CCD_MAX_X"))
        self.height = int(indi.number(self.device, "CCD_INFO", "CCD_MAX_Y"))
        self.pitch = indi.number(self.device, "CCD_INFO", "CCD_PIXEL_SIZE_X")
        self.original = {}
        self.queue = asyncio.Queue(maxsize=3)
        self.dropped = 0
        self.bayer = None
        with suppress(ValueError):
            pattern = indi.value(self.device, "CCD_CFA", "CFA_TYPE").upper()
            if pattern in COLORS and pattern != "RGB":
                x = int(indi.number(self.device, "CCD_CFA", "CFA_OFFSET_X")) % 2
                y = int(indi.number(self.device, "CCD_CFA", "CFA_OFFSET_Y")) % 2
                self.bayer = "".join(pattern[((row+y)%2)*2+(col+x)%2] for row in range(2) for col in range(2))
        self.sensor = ROI(x=0, y=0, width=self.width, height=self.height)
        self.window = self.sensor
        self.started = False
        self.subscribed = False

    def max_rate(self):
        with suppress(ValueError):
            return indi.number(self.device, "FPS", "AVG_FPS")
        return None

    def receive(self, payload, kind, stamp):
        if kind not in {".stream", ".stream.z", ".stream_jpg"}:
            return
        if self.queue.full():
            self.queue.get_nowait()
            self.dropped += 1
        self.queue.put_nowait((payload, kind, stamp))

    def alignment(self):
        frame = indi.writable_vector(self.device, "CCD_FRAME")
        def multiple(key, base):
            if key in frame:
                with suppress(ValueError, TypeError):
                    return math.lcm(base, max(1, round(float(frame.member(key).step))))
            return base
        return [multiple("X", 2), multiple("Y", 2), multiple("WIDTH", 8), multiple("HEIGHT", 2)]

    def validate_roi(self, roi):
        if roi.x + roi.width > self.width or roi.y + roi.height > self.height:
            raise ValueError("ROI extends beyond the active sensor")
        if roi != self.sensor and any(v % step for v, step in zip(roi.values().values(), self.alignment())):
            raise ValueError("ROI must follow the displayed camera alignment values")
        return roi

    async def update(self, field, values):
        if field not in self.original:
            prop = indi.vector(self.device, field)
            self.original[field] = {member: prop[member] for member in values}
        await indi.send(self.backend, self.device, field, values, wait=False)
        deadline = time.monotonic()+4
        while time.monotonic() < deadline:
            prop = indi.vector(self.device, field)
            if prop.state == "Alert":
                raise ValueError(f"The camera rejected {field}")
            if all((str(prop[key]) == str(value) if isinstance(value, str) else
                    math.isclose(indi.number(self.device, field, key), value, rel_tol=.0001, abs_tol=.000001))
                   for key, value in values.items()) and prop.state != "Busy":
                return
            await asyncio.sleep(.05)
        raise ValueError(f"The camera did not confirm {field}")

    async def start(self, settings):
        if not self.capable:
            raise ValueError("This driver does not expose INDI video streaming")
        if indi.vector(self.device, "CCD_EXPOSURE").state == "Busy" or indi.enabled(
            self.device, "CCD_VIDEO_STREAM", "STREAM_ON"
        ):
            raise ValueError("The camera is already exposing or streaming")
        roi = self.validate_roi(settings.roi or self.sensor)
        self.window = self.sensor if settings.track_roi else roi
        if settings.track_roi and (not settings.roi or roi == self.sensor):
            raise ValueError("Enable ROI tracking with a custom crop smaller than the sensor")
        if "HOR_BIN" in indi.writable_vector(self.device, "CCD_BINNING"):
            await self.update("CCD_BINNING", {"HOR_BIN": 1, "VER_BIN": 1})
        if indi.writable_vector(self.device, "CCD_FRAME"):
            await self.update("CCD_FRAME", self.window.values())
        elif self.window != self.sensor:
            raise ValueError("The camera does not expose hardware subframing")
        stream_frame = indi.writable_vector(self.device, "CCD_STREAM_FRAME")
        if stream_frame and all(key in stream_frame for key in roi.values()):
            # Remove any stream-only crop left behind by another client.
            await self.update("CCD_STREAM_FRAME", ROI(x=0, y=0, width=self.window.width, height=self.window.height).values())
        if settings.gain is not None:
            field, member = indi.camera_control(self.device, "gain")
            await self.update(field, {member: settings.gain})
        await self.update("STREAMING_EXPOSURE", {"STREAMING_EXPOSURE_VALUE": settings.exposure_ms/1000})
        for field, choice in (("CCD_STREAM_ENCODER", "RAW"), ("STREAM_FULL_DEPTH", f"FULL_DEPTH_{settings.bit_depth}BIT"),
                              ("CCD_COMPRESSION", "INDI_DISABLED")):
            prop = indi.writable_vector(self.device, field)
            if choice in prop:
                # Keep the complete switch vector so original choices restore.
                await self.update(field, {k: "On" if k == choice else "Off" for k in prop})
        limits = indi.writable_vector(self.device, "LIMITS")
        if "LIMITS_PREVIEW_FPS" in limits:
            cap = min(120, int(float(limits.member("LIMITS_PREVIEW_FPS").max)))
            if cap:
                await self.update("LIMITS", {"LIMITS_PREVIEW_FPS": cap})
        self.backend.video_receivers[self.name] = self.receive
        self.subscribed = True
        await self.backend.send_enableBLOB("Also", self.name, "CCD1")
        self.started = True
        await indi.send(self.backend, self.device, "CCD_VIDEO_STREAM", {"STREAM_ON": "On", "STREAM_OFF": "Off"}, wait=False)
        return roi

    async def stop(self):
        try:
            if self.started:
                await indi.send(self.backend, self.device, "CCD_VIDEO_STREAM",
                                {"STREAM_OFF": "On", "STREAM_ON": "Off"}, wait=False)
                for _ in range(40):
                    if not indi.enabled(self.device, "CCD_VIDEO_STREAM", "STREAM_ON"):
                        break
                    await asyncio.sleep(.05)
                else:
                    raise ValueError("The camera did not confirm that streaming stopped")
        finally:
            if self.subscribed:
                self.backend.video_receivers.pop(self.name, None)
                await self.backend.send_enableBLOB("Never", self.name, "CCD1")
        # Restore sensor geometry before its dependent stream ROI.
        names = list(reversed(self.original))
        if "CCD_STREAM_FRAME" in names:
            names.remove("CCD_STREAM_FRAME")
            names.append("CCD_STREAM_FRAME")
        for field in names:
            try:
                values = self.original[field]
                if indi.vector(self.device, field).vectortype == "NumberVector":
                    values = {key: float(value) for key, value in values.items()}
                await indi.send(self.backend, self.device, field, values)
            except ValueError:
                logging.getLogger(__name__).exception("Could not restore camera option %s", field)

    def decode(self, payload, kind, depth):
        if kind == ".stream_jpg":
            raise ValueError("The camera provides JPEG-only video. Scientific SER requires raw streaming")
        if kind == ".stream.z":
            import zlib
            expected = self.width*self.height*(depth//8)*3
            decoder = zlib.decompressobj()
            payload = decoder.decompress(payload, expected+1)
            if not decoder.eof or len(payload) > expected:
                raise ValueError("Invalid compressed video frame")
        # Some drivers acknowledge the CCD frame but continue streaming the
        # whole sensor. In that case keep the exact requested crop in software.
        w, h = self.window.width, self.window.height
        samples = len(payload) // (depth//8)
        candidates = [(w,h,1), (self.width,self.height,1)]
        if self.bayer is None:
            candidates.extend(((w,h,3), (self.width,self.height,3)))
        matched = next(((width,height,channels) for width,height,channels in candidates
                        if samples == width*height*channels and len(payload) == samples*(depth//8)), None)
        if matched is None:
            raise ValueError(f"Incoming camera stream has {len(payload)} bytes for {w} × {h} at {depth} bits")
        width, height, channels = matched
        frame = np.frombuffer(payload, dtype="<u2" if depth == 16 else "u1").reshape(
            (height,width,3) if channels == 3 else (height,width))
        if (width,height) != (w,h):
            x,y = self.window.x,self.window.y
            frame = frame[y:y+h,x:x+w]
        return frame

    async def frame(self, depth, timeout=8):
        try:
            payload, kind, stamp = await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError as exc:
            raise ValueError("No video frames arrived from the camera") from exc
        return await asyncio.to_thread(self.decode, payload, kind, depth), stamp


@router.get("/camera/{server}/{number}")
async def camera_info(server: int, number: int):
    try:
        camera = CameraROIController(server, number)
        try:
            gain_field, gain_key = indi.camera_control(camera.device, "gain")
            gain = indi.number(camera.device, gain_field, gain_key)
        except ValueError:
            gain = None
        return {"name":camera.name, "width":camera.width, "height":camera.height, "pitch":camera.pitch,
                "streaming":camera.capable, "alignment":camera.alignment(), "gain":gain,
                "full_depth":"FULL_DEPTH_16BIT" in indi.writable_vector(camera.device, "STREAM_FULL_DEPTH")}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def topocentric(body, location, stamp):
    position = get_body(body, stamp, location, ephemeris="builtin")
    apparent = position.transform_to(TETE(obstime=stamp, location=location))
    # Strip distance so an offset is applied to a sky direction rather than
    # changing the observation origin when transforming to driver coordinates.
    direction = SkyCoord(apparent.ra, apparent.dec, frame=apparent.frame.replicate_without_data()).icrs
    return direction, position.distance


def apparent_radius(body, distance, pitch, focal_length):
    if body not in {"sun", "moon"} or not focal_length or distance is None:
        return None
    km = 695700 if body == "sun" else 1737.4
    angular_radius = math.asin(km/distance.to_value(u.km))*206264.806
    return angular_radius/(206.265*pitch/focal_length)


def make_preview(frame, depth):
    pixels = (frame >> 8).astype(np.uint8) if depth == 16 else frame
    image = Image.fromarray(pixels)
    image.thumbnail((1200, 900))
    output = io.BytesIO()
    image.save(output, "JPEG", quality=82)
    return output.getvalue()


def crop_at(roi, frame, position):
    if position is None:
        left, top = roi.x, roi.y
    else:
        left = round((position[0]-roi.width/2)/2)*2
        top = round((position[1]-roi.height/2)/2)*2
    left = max(0, min((frame.shape[1]-roi.width)//2*2, left))
    top = max(0, min((frame.shape[0]-roi.height)//2*2, top))
    return frame[top:top+roi.height, left:left+roi.width], left, top


@dataclass
class VideoRun:
    task: asyncio.Task | None = None
    stop: asyncio.Event | None = None
    state: str = "Idle"
    error: str = ""
    tracking: str = ""
    frames: int = 0
    dropped: int = 0
    fps: float | None = None
    preview: bytes | None = None
    version: int = 0
    last_file: str | None = None
    last_root: Path | None = None
    feature: tuple[float, float] | None = None
    position: tuple[float, float] | None = None
    crop: tuple[int, int, int, int] | None = None
    mode: Mode | None = None
    recording: bool = False
    started: float = 0

    def status(self):
        return {name:getattr(self,name) for name in
                ("state","error","tracking","frames","dropped","fps","version","last_file","crop","position","mode","recording")}


run = VideoRun()
start_lock = asyncio.Lock()


def record_path(body, stack):
    acq.check_storage_mount()
    root, _ = acq.roots()
    root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc)
    folder = Path("Video")/stamp.strftime("%Y-%m-%d")/body.title()
    fd = stack.enter_context(acq.capture_parent(root, folder, shared=root.name == "Astro Captures"))
    filename = f"{body.title()}_{stamp:%Y-%m-%d_%H%M%S}_{uuid.uuid4().hex[:8]}.ser"
    relative = folder / filename
    return Path(f"/proc/self/fd/{fd}")/filename, root, str(relative)


def storage_space(path):
    minimum = float(os.environ.get("ASTROAPP_MIN_FREE_GB", "20")) * 1024**3
    if shutil.disk_usage(path).free < minimum:
        raise ValueError("Video storage is below the configured free-space minimum")


async def acquire(settings, record, ready):
    camera = writer = path = None
    tracker = PlanetaryTracker()
    stack = ExitStack()
    try:
        async with reserve("video"):
            try:
                camera = CameraROIController(settings.server, settings.camera)
                radius = None
                if settings.mount and settings.focal_length and settings.mode != "planetary":
                    mount = motion.Mount(acq.server_url(settings.mount.server_id), settings.mount)
                    _, distance = await asyncio.to_thread(topocentric, settings.target, mount.location, Time.now())
                    radius = apparent_radius(settings.target, distance, camera.pitch, settings.focal_length)
                if settings.track_roi and settings.method in {"disk","partial","prominence"} and radius is None:
                    raise ValueError("A valid observing site and focal length are required for limb tracking")
                if record:
                    path, root, relative = record_path(settings.target, stack)
                    storage_space(path.parent)
                roi = await camera.start(settings)
                run.state = "Recording" if record else "Preview"
                ready.set_result(None)
                begin = time.monotonic()
                last_preview = last_disk_check = begin-2
                position = None
                while not run.stop.is_set() and (settings.seconds is None or time.monotonic()-begin < settings.seconds):
                    frame, stamp = await camera.frame(settings.bit_depth)
                    now = time.monotonic()
                    show = now-last_preview >= .12
                    if show and (settings.track_roi or not record):
                        def track():
                            image = luminance(frame)
                            if pending := run.feature:
                                run.feature = None
                                tracker.lock(image, pending[0]-camera.window.x, pending[1]-camera.window.y)
                            return tracker.measure(image, settings.method, radius)
                        try:
                            position = await asyncio.to_thread(track)
                            run.position = position
                            run.tracking = f"Locked at {position[0]:.1f}, {position[1]:.1f} px"
                        except TargetLost as exc:
                            run.position = None
                            run.tracking = str(exc)
                    if settings.track_roi:
                        cropped, x, y = crop_at(roi, frame, position)
                    else:
                        cropped, x, y = frame, camera.window.x, camera.window.y
                    if record:
                        if now-last_disk_check >= 1:
                            acq.check_storage_mount()
                            storage_space(path.parent)
                            last_disk_check = now
                        if writer is None:
                            color = "RGB" if cropped.ndim == 3 else camera.bayer
                            writer = await asyncio.to_thread(SerWriter, path, roi.width, roi.height,
                                                             settings.bit_depth, color, camera.name)
                        await asyncio.to_thread(writer.write, cropped, stamp)
                    run.frames += 1
                    run.dropped = camera.dropped
                    if show:
                        run.crop = x,y,roi.width,roi.height
                        run.preview = await asyncio.to_thread(make_preview, cropped, settings.bit_depth)
                        run.version += 1
                        run.fps = camera.max_rate() or run.frames/max(.001, now-begin)
                        last_preview = now
            finally:
                try:
                    if camera:
                        await camera.stop()
                finally:
                    if writer:
                        saved = await asyncio.to_thread(writer.close)
                        if saved:
                            run.last_root, run.last_file = root, relative
        run.state = "Completed"
    except Exception as exc:
        logging.getLogger(__name__).exception("Video acquisition failed")
        run.state = "Error"
        run.error = str(exc)
        if not ready.done():
            ready.set_exception(exc)
    finally:
        stack.close()


@router.get("/recording")
def download_recording():
    path = acq.archive_path(run.last_root, run.last_file) if run.last_file and run.last_root else None
    if not path or not path.is_file():
        raise HTTPException(404, "No completed recording is available")
    return FileResponse(path, filename=path.name, media_type="application/octet-stream")


@router.get("/status")
def status():
    return run.status()


@router.get("/preview")
def preview():
    if run.preview is None:
        raise HTTPException(404, "No video preview")
    return Response(run.preview, media_type="image/jpeg", headers={"Cache-Control":"no-store"})


@router.post("/start/{kind}")
async def start(kind: Literal["preview","record"], settings: RecordingRequest, digest=Depends(security.require_session)):
    try:
        settings.verify(digest)
        async with start_lock:
            if run.task and not run.task.done():
                raise ValueError("Stop the active video session first")
            run.stop = asyncio.Event()
            run.state, run.error, run.tracking, run.mode = "Starting", "", "", settings.mode
            run.frames = run.dropped = 0
            run.position = run.crop = run.preview = run.fps = None
            run.feature = ((settings.feature_x, settings.feature_y)
                           if settings.feature_x is not None and settings.feature_y is not None else None)
            run.recording = kind == "record"
            ready = asyncio.get_running_loop().create_future()
            run.task = asyncio.create_task(acquire(settings, run.recording, ready))
            await asyncio.shield(ready)
            return run.status()
    except (ValueError, OSError) as exc:
        raise HTTPException(409, str(exc)) from exc


class Feature(BaseModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)


@router.post("/feature")
async def feature(body: Feature):
    if run.state not in {"Preview","Recording"}:
        raise HTTPException(409, "Start video preview first")
    run.feature = body.x, body.y
    return {"queued": True}


async def shutdown():
    if run.stop:
        run.stop.set()
    if run.task and not run.task.done():
        with suppress(Exception):
            await run.task


@router.post("/stop")
async def stop():
    if run.stop:
        run.stop.set()
    return run.status()


class SolarSystemAutoCenter:
    @staticmethod
    async def center(camera, body, mount, radius, stop):
        settings = body.model_copy(update={"roi":None, "track_roi":False})
        tracker = PlanetaryTracker()
        scale = 206.265*camera.pitch/body.focal_length
        try:
            await camera.start(settings)
            for attempt in range(8):
                motion.ensure_not_cancelled(stop)
                # Do not reuse frames buffered during the previous slew.
                while not camera.queue.empty():
                    camera.queue.get_nowait()
                frame, _ = await camera.frame(body.bit_depth)
                motion.ensure_not_cancelled(stop)
                image = await asyncio.to_thread(luminance, frame)
                if body.feature_x is not None and body.feature_y is not None:
                    if attempt == 0:
                        tracker.lock(image, body.feature_x, body.feature_y)
                    x, y = await asyncio.to_thread(tracker.feature, image)
                elif body.method == "feature":
                    raise ValueError("Select a lunar surface feature in a full-sensor preview first")
                else:
                    method = body.method
                    x, y = await asyncio.to_thread(tracker.measure, image, method, radius)
                dx, dy = (x-(camera.width-1)/2)*scale, ((camera.height-1)/2-y)*scale
                if math.hypot(dx,dy) <= body.tolerance*scale:
                    return
                if body.mirrored:
                    dx = -dx
                angle = math.radians(body.angle)
                east = dx*math.cos(angle)+dy*math.sin(angle)
                north = dy*math.cos(angle)-dx*math.sin(angle)
                distance = math.hypot(east,north)
                # Small bounded corrections allow verification of frame orientation.
                step = min(distance,60)
                pointing = mount.from_driver(*await mount.current(), Time.now())
                correction = pointing.directional_offset_by(math.atan2(east,north)*u.rad,step*u.arcsec)
                await mount.check_target_altitude(correction)
                await mount.slew(correction,stop,correction_deg=step/3600)
            raise ValueError("Visual centering did not converge. Verify camera angle, mirroring and target visibility")
        finally:
            await camera.stop()


@router.post("/point")
async def point(body: CenterRequest, digest=Depends(security.require_session)):
    try:
        body.verify(digest)
        if body.mount is None:
            raise ValueError("Select a connected mount and observing location")
        if body.center and (not body.focal_length or body.camera is None):
            raise ValueError("Connect a video camera and enter the effective focal length before visual centering")
        url = acq.server_url(body.mount.server_id)

        async def target(mount):
            sky, _ = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
            return sky

        async def slew_and_center(mount, stop):
            result = await MountTrackingManager.change(url, body.mount.number, body.mode)
            if result["warning"] and body.mode == "solar":
                raise ValueError(result["warning"])
            sky, distance = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
            await mount.check_target_altitude(sky)
            # A user-selected feature already belongs to the current field.
            if body.feature_x is None or body.feature_y is None:
                await mount.slew(sky, stop)
            if body.center:
                camera = CameraROIController(body.server, body.camera)
                radius = apparent_radius(body.target,distance,camera.pitch,body.focal_length)
                await SolarSystemAutoCenter.center(camera,body,mount,radius,stop)

        return await acq.run_manual_motion(body.mount,target,center=slew_and_center,check_altitude=True)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
