"""Server-owned INDI video acquisition and solar-system pointing."""
import asyncio
import base64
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
from xml.etree import ElementTree as ET

from .indi_stream import Frames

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
            if acq.coordinator.mount_job:
                raise ValueError("Another operation is using the mount")
            await motion.require_idle_guider()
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
    exposure_ms: float = Field(ge=1, le=2000)
    gain: int | None = Field(default=None, ge=0)
    roi: ROI | None = None
    track_roi: bool = False
    focal_length: float | None = Field(default=None, gt=0, le=20000)
    mount: motion.MountConfig | None = None
    bit_depth: Literal[16] = 16
    feature_x: float | None = Field(default=None, ge=0)
    feature_y: float | None = Field(default=None, ge=0)


class RecordingRequest(CameraRequest):
    seconds: int | None = Field(default=None, ge=1, le=3600)


class CenterRequest(CameraRequest):
    camera: int | None = Field(default=None, ge=1)
    center: bool = False
    slew_first: bool = True
    tolerance: float = Field(default=10, ge=2, le=100)


@asynccontextmanager
async def reserve_camera(url, number):
    from .guiding import guider
    key = (url,number)
    async with acq.coordinator.controls:
        coordinator = acq.coordinator
        from .focus import run as focus_run
        if (key in coordinator.video_cameras or any(endpoint == key for _,endpoint,_,_ in coordinator.active.values())
                or (guider.alive and guider.camera == number)
                or (coordinator.mount_job == "focus" and focus_run.state.get("camera") == number)):
            raise ValueError("This camera is already in use")
        coordinator.video_cameras.add(key)
    try:
        yield
    finally:
        acq.coordinator.video_cameras.discard(key)


class VideoTransport:
    """Receive large video BLOBs independently of the INDI control socket."""

    def __init__(self, name, receive):
        self.name = name
        self.receive = receive
        self.writer = self.task = None

    async def start(self, host, port):
        reader, self.writer = await asyncio.wait_for(asyncio.open_connection(host,port),5)
        self.writer.write(ET.tostring(ET.Element("getProperties",version="1.7",device=self.name)))
        element = ET.Element("enableBLOB",device=self.name,name="CCD1")
        element.text = "Also"
        self.writer.write(ET.tostring(element))
        await self.writer.drain()
        self.task = asyncio.create_task(self.read(reader))

    def decode(self, raw):
        root = ET.fromstring(raw)
        if root.tag == "setBLOBVector" and root.get("device") == self.name and root.get("name") == "CCD1":
            return [(base64.b64decode(item.text or ""),item.get("format","").lower()) for item in root]
        return []

    async def read(self, reader):
        frames = Frames()
        while packet := await reader.read(65536):
            for raw in frames.feed(packet):
                if raw.startswith(b"<setBLOBVector"):
                    try:
                        for payload,kind in await asyncio.to_thread(self.decode,raw):
                            self.receive(payload,kind,time.time_ns())
                    except (ValueError, ET.ParseError):
                        logging.getLogger(__name__).warning("Discarded malformed INDI video frame")

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
        if self.writer:
            self.writer.close()
            with suppress(OSError):
                await self.writer.wait_closed()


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
        self.snapshotting = False
        self.preview_note = ""
        self.transport = None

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

    async def update(self, field, values, *, stream_geometry=False):
        if not stream_geometry and field not in self.original:
            prop = indi.vector(self.device, field)
            self.original[field] = {member: prop[member] for member in values}
        if stream_geometry:
            await indi.send(self.backend,self.device,field,values,wait=False,validate_limits=False)
        else:
            await indi.send(self.backend,self.device,field,values,wait=False)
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

    async def set_exposure(self, milliseconds):
        if self.snapshotting:
            self.snapshot_exposure = milliseconds / 1000
            return
        exposure_vector = indi.vector(self.device,"STREAMING_EXPOSURE")
        stream_settings = {"STREAMING_EXPOSURE_VALUE": milliseconds/1000}
        if "STREAMING_DIVISOR_VALUE" in exposure_vector:
            bytes_per_frame = self.window.width*self.window.height*2
            max_transport_fps = max(1, (48*1024**2)//bytes_per_frame)
            stream_settings["STREAMING_DIVISOR_VALUE"] = min(
                int(float(exposure_vector.member("STREAMING_DIVISOR_VALUE").max)),
                max(1,math.ceil(1000/(milliseconds*max_transport_fps))),
            )
        await self.update("STREAMING_EXPOSURE", stream_settings)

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
        format_field = "CCD_VIDEO_FORMAT" if indi.writable_vector(self.device, "CCD_VIDEO_FORMAT") else "CCD_CAPTURE_FORMAT"
        formats = indi.writable_vector(self.device, format_field)
        wanted = next((key for key in formats if key.upper().endswith(f"RAW{settings.bit_depth}")), None)
        if wanted:
            await self.update(format_field, {key: "On" if key == wanted else "Off" for key in formats})
        if "HOR_BIN" in indi.writable_vector(self.device, "CCD_BINNING"):
            await self.update("CCD_BINNING", {"HOR_BIN": 1, "VER_BIN": 1})
        if indi.writable_vector(self.device, "CCD_FRAME"):
            await self.update("CCD_FRAME", self.window.values())
        elif self.window != self.sensor:
            raise ValueError("The camera does not expose hardware subframing")
        stream_frame = indi.writable_vector(self.device, "CCD_STREAM_FRAME")
        if stream_frame and all(key in stream_frame for key in roi.values()):
            # CCD_FRAME already confirmed this geometry at bin 1. The
            # stream property's advertised max can lag behind a frame change.
            full_stream = ROI(x=0,y=0,width=self.window.width,height=self.window.height).values()
            if any(indi.number(self.device,"CCD_STREAM_FRAME",key) != value for key,value in full_stream.items()):
                await self.update("CCD_STREAM_FRAME",full_stream,stream_geometry=True)
        if settings.gain is not None:
            field, member = indi.camera_control(self.device, "gain")
            await self.update(field, {member: settings.gain})
        await self.set_exposure(settings.exposure_ms)
        for field, choice in (("CCD_STREAM_ENCODER", "RAW"), ("STREAM_FULL_DEPTH", f"FULL_DEPTH_{settings.bit_depth}BIT"),
                              ("CCD_COMPRESSION", "INDI_DISABLED")):
            prop = indi.writable_vector(self.device, field)
            if choice in prop:
                # Keep the complete switch vector so original choices restore.
                await self.update(field, {k: "On" if k == choice else "Off" for k in prop})
        limits = indi.writable_vector(self.device, "LIMITS")
        if "LIMITS_PREVIEW_FPS" in limits:
            frame_bytes = self.window.width*self.window.height*(settings.bit_depth//8)
            # Leave headroom for INDI's base64 and for other devices sharing the USB bus.
            budget = max(2, (64*1024**2)//frame_bytes)
            cap = min(120, budget, int(float(limits.member("LIMITS_PREVIEW_FPS").max)))
            if cap:
                await self.update("LIMITS", {"LIMITS_PREVIEW_FPS": cap})
        self.transport = VideoTransport(self.name,self.receive)
        await self.transport.start(self.backend.indihost,self.backend.indiport)
        self.started = True
        self.stream_started = datetime.now(timezone.utc)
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
            self.started = False
            if self.transport:
                await self.transport.close()
                self.transport = None
            if self.snapshotting:
                self.backend.pending.discard(self.name)
                self.backend.images.pop(self.name,None)
                if indi.vector(self.device,"CCD_EXPOSURE").state == "Busy":
                    with suppress(ValueError):
                        await indi.send(self.backend,self.device,"CCD_ABORT_EXPOSURE",{"ABORT":"On"},wait=False)
                self.snapshotting = False
            if self.subscribed:
                self.subscribed = False
                await self.backend.send_enableBLOB("Never", self.name, "CCD1")
        # Restore sensor geometry before its dependent stream ROI.
        names = list(reversed(self.original))
        for dependent in ("CCD_CAPTURE_FORMAT","CCD_VIDEO_FORMAT","CCD_FRAME","CCD_STREAM_FRAME"):
            if dependent in names:
                names.remove(dependent)
                names.append(dependent)
        for field in names:
            try:
                values = self.original[field]
                if indi.vector(self.device, field).vectortype == "NumberVector":
                    values = {key: float(value) for key, value in values.items()}
                await indi.send(self.backend, self.device, field, values)
            except ValueError:
                logging.getLogger(__name__).exception("Could not restore camera option %s", field)
        self.original.clear()

    async def start_snapshots(self, settings):
        self.window = self.sensor if settings.track_roi else self.validate_roi(settings.roi or self.sensor)
        if "HOR_BIN" in indi.writable_vector(self.device, "CCD_BINNING"):
            await self.update("CCD_BINNING", {"HOR_BIN": 1, "VER_BIN": 1})
        await self.update("CCD_FRAME",self.window.values())
        if settings.gain is not None:
            field, member = indi.camera_control(self.device,"gain")
            await self.update(field,{member:settings.gain})
        for field, member in (("CCD_FRAME_TYPE","FRAME_LIGHT"),("UPLOAD_MODE","UPLOAD_CLIENT"),
                              ("CCD_COMPRESSION","INDI_DISABLED")):
            prop = indi.writable_vector(self.device,field)
            if member in prop:
                await self.update(field,{key:"On" if key==member else "Off" for key in prop})
        self.snapshot_exposure = settings.exposure_ms/1000
        self.snapshotting = self.subscribed = True
        await self.backend.send_enableBLOB("Also",self.name,"CCD1")

    async def snapshot(self,timeout=12):
        self.backend.images.pop(self.name,None)
        self.backend.pending.add(self.name)
        await indi.send(self.backend,self.device,"CCD_EXPOSURE",{"CCD_EXPOSURE_VALUE":self.snapshot_exposure},wait=False)
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            if payload := self.backend.images.pop(self.name,None):
                pixels = await asyncio.to_thread(indi.decode_fits,payload,self.window.width,self.window.height)
                return pixels,time.time_ns()
            if indi.vector(self.device,"CCD_EXPOSURE").state == "Alert":
                raise ValueError("The driver rejected the full-resolution preview exposure")
            await asyncio.sleep(.05)
        raise ValueError("No full-resolution preview exposure was received")

    async def first_frame(self, settings, *, allow_snapshot):
        roi = await self.start(settings)
        try:
            return roi, await self.frame(settings.bit_depth,timeout=6 if allow_snapshot else 12)
        except ValueError as exc:
            if not allow_snapshot or self.window != self.sensor or not str(exc).startswith("No video frames"):
                raise
            logging.getLogger(__name__).warning("%s native stream unavailable: %s",self.name,exc)
        await self.stop()
        await self.start_snapshots(settings)
        try:
            return roi, await self.snapshot(timeout=6)
        except ValueError as exc:
            if settings.track_roi:
                raise
            logging.getLogger(__name__).warning("%s full-sensor snapshots unavailable: %s",self.name,exc)
        # Preserve as much finder field as the camera can actually deliver.
        # The preview reports the real dimensions of the fallback ROI.
        _,_,step_x,step_y = self.alignment()
        sizes = [(int(self.width*ratio),int(self.height*ratio)) for ratio in (.98,.90,.75)]
        sizes.extend(((1920,1080),(1280,720),(640,480)))
        for requested_width,requested_height in sizes:
            if requested_width > self.width or requested_height > self.height:
                continue
            await self.stop()
            width = requested_width//step_x*step_x
            height = requested_height//step_y*step_y
            if width < 8 or height < 2 or (width,height)==(self.width,self.height):
                continue
            adjusted = ROI(x=(self.width-width)//4*2,y=(self.height-height)//4*2,width=width,height=height)
            try:
                await self.start(settings.model_copy(update={"roi":adjusted}))
                frame = await self.frame(settings.bit_depth,timeout=4)
                self.preview_note = f"The camera rejected native readout. Previewing {width} × {height}."
                return adjusted, frame
            except ValueError:
                continue
        raise ValueError("The camera did not supply native video, full-resolution exposures or a large preview ROI. "
                         "Select a smaller video ROI or reconnect the camera on a SuperSpeed USB port.")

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
        if self.snapshotting:
            return await self.snapshot()
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            try:
                payload,kind,stamp = await asyncio.wait_for(self.queue.get(),min(.3,max(.01,end-time.monotonic())))
                return await asyncio.to_thread(self.decode,payload,kind,depth),stamp
            except TimeoutError:
                if self.transport and self.transport.task and self.transport.task.done():
                    raise ValueError("No video frames arrived from the camera: INDI image transport closed")
                recent = next((message for stamp,message in self.device.messages
                               if stamp >= self.stream_started and "Failed to read video data" in message), None)
                if recent:
                    raise ValueError(f"No video frames arrived from the camera: {recent}")
        raise ValueError("No video frames arrived from the camera")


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
    km = {"sun": 695700, "moon": 1737.4, "saturn": 60268}.get(body)
    if km is None or not focal_length or distance is None:
        return None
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
    exposure_ms: float | None = None
    preview_note: str = ""
    started: float = 0
    endpoint: tuple[int,int] | None = None
    source: CameraROIController | None = None
    raw: tuple[np.ndarray,int] | None = None

    def status(self):
        return {name:getattr(self,name) for name in
                ("state","error","tracking","frames","dropped","fps","version","last_file","crop","position","mode","recording","preview_note","exposure_ms")}


run = VideoRun()
start_lock = asyncio.Lock()
preview_exposure_lock = asyncio.Lock()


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
        async with reserve_camera(acq.server_url(settings.server), settings.camera):
            try:
                camera = CameraROIController(settings.server, settings.camera)
                run.endpoint, run.source = (settings.server,settings.camera), camera
                radius = None
                if settings.mount and settings.focal_length and settings.target in {"sun", "moon", "saturn"}:
                    mount = motion.Mount(acq.server_url(settings.mount.server_id), settings.mount)
                    _, distance = await asyncio.to_thread(topocentric, settings.target, mount.location, Time.now())
                    radius = apparent_radius(settings.target, distance, camera.pitch, settings.focal_length)
                if settings.track_roi and settings.method in {"disk","partial","prominence"} and radius is None:
                    raise ValueError("A valid observing site and focal length are required for limb tracking")
                if record:
                    path, root, relative = record_path(settings.target, stack)
                    storage_space(path.parent)
                roi, first = await camera.first_frame(settings,allow_snapshot=not record)
                run.state = "Recording" if record else "Snapshot Preview" if camera.snapshotting else "Preview"
                run.exposure_ms = settings.exposure_ms
                run.preview_note = camera.preview_note
                ready.set_result(None)
                begin = time.monotonic()
                last_preview = last_disk_check = begin-2
                position = None
                while not run.stop.is_set() and (settings.seconds is None or time.monotonic()-begin < settings.seconds):
                    frame, stamp = first if first is not None else await camera.frame(settings.bit_depth)
                    first = None
                    run.raw = frame, stamp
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
                        depth = 16 if cropped.dtype.itemsize>1 else 8
                        run.preview = await asyncio.to_thread(make_preview, cropped,depth)
                        run.version += 1
                        run.fps = (None if camera.snapshotting else camera.max_rate()) or run.frames/max(.001, now-begin)
                        last_preview = now
            finally:
                try:
                    if camera:
                        async with preview_exposure_lock:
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
        run.endpoint = run.source = run.raw = None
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
            run.preview_note = ""
            run.exposure_ms = None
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


class PreviewExposure(BaseModel):
    exposure_ms: float = Field(ge=1, le=2000)
    solar_permit: str | None = None


@router.post("/exposure")
async def update_preview_exposure(body: PreviewExposure, digest=Depends(security.require_session)):
    source = run.source
    async with preview_exposure_lock:
        if (source is None or run.source is not source or run.state not in {"Preview", "Snapshot Preview"}
                or run.stop is None or run.stop.is_set()):
            raise HTTPException(409, "Start a video preview before changing its exposure")
        try:
            require_solar(run.mode,body.solar_permit,digest)
            await source.set_exposure(body.exposure_ms)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        run.exposure_ms = body.exposure_ms
        return {"exposure_ms":run.exposure_ms}


class Feature(BaseModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)


@router.post("/feature")
async def feature(body: Feature):
    if run.state not in {"Preview","Snapshot Preview","Recording"}:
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
    def correction(vector, response, maximum):
        east, north = np.linalg.solve(response, -np.asarray(vector, dtype=float))
        length = math.hypot(east, north)
        if not math.isfinite(length):
            raise ValueError("Visual centering could not determine a finite mount correction")
        factor = min(1., maximum/max(length,1e-9))
        return east*factor, north*factor

    @staticmethod
    async def center(camera, body, mount, radius, stop, live=False):
        settings = body.model_copy(update={"roi":None, "track_roi":False})
        tracker = PlanetaryTracker()
        scale = 206.265*camera.pitch/body.focal_length
        selected = body.feature_x is not None and body.feature_y is not None
        if body.method == "feature" and not selected:
            raise ValueError("Select a lunar surface feature in a full-sensor preview first")
        pier = None
        with suppress(ValueError):
            observed = await mount.read("sideofpier")
            if observed in (0, 1):
                pier = observed

        initial_frame = None
        async def read_point():
            nonlocal initial_frame
            motion.ensure_not_cancelled(stop)
            if live:
                if run.source is not camera:
                    raise ValueError("Video preview stopped during centering")
                previous = run.raw[1] if run.raw else 0
                deadline = time.monotonic()+10
                while not run.raw or run.raw[1] <= previous:
                    motion.ensure_not_cancelled(stop)
                    if run.source is not camera or time.monotonic() >= deadline:
                        raise ValueError("No fresh preview frame arrived for centering")
                    await asyncio.sleep(.08)
                frame, _ = run.raw
            elif initial_frame is not None:
                frame, _ = initial_frame
                initial_frame = None
            else:
                while not camera.queue.empty():
                    camera.queue.get_nowait()
                frame, _ = await camera.frame(body.bit_depth)
            motion.ensure_not_cancelled(stop)
            image = await asyncio.to_thread(luminance, frame)
            if selected:
                if tracker.template is None:
                    tracker.lock(image,body.feature_x-camera.window.x,body.feature_y-camera.window.y)
                x, y = await asyncio.to_thread(tracker.feature, image)
            else:
                x, y = await asyncio.to_thread(tracker.measure, image, body.method, radius)
            # When a user framed a smaller live ROI they are centering in
            # that active sensor window. Full sensor is the default.
            return np.array([x-(image.shape[1]-1)/2, y-(image.shape[0]-1)/2])

        from .guiding import PULSE
        pulse_rates = None
        with suppress(ValueError):
            controls = await mount.read("motioncontrols")
            rates = controls.get("axis_guide_rates", {})
            _, device, _, _ = indi.selected(mount.url, mount.path + "connected")
            if (await mount.read("tracking")
                    and all(isinstance(rates.get(axis), (float, int)) and rates[axis] > 0 for axis in ("ra", "dec"))
                    and all({positive, negative} <= indi.writable_vector(device, field).keys()
                            for field, positive, negative in PULSE)):
                pulse_rates = rates

        async def move(east, north):
            motion.ensure_not_cancelled(stop)
            distance = math.hypot(east,north)
            stamp = Time.now()
            initial = mount.from_driver(*await mount.current(), stamp)
            goal = initial.directional_offset_by(math.atan2(east,north)*u.rad,distance*u.arcsec)
            await mount.check_target_altitude(goal)
            if pulse_rates and distance <= 18 and abs(initial.dec.deg) < 80:
                if pier is not None and await mount.read("sideofpier") != pier:
                    raise ValueError("Mount pier side changed during visual centering")
                from math import cos, radians
                west_seconds = -east / (15.041 * pulse_rates["ra"] * cos(radians(initial.dec.deg)))
                north_seconds = north / (15.041 * pulse_rates["dec"])
                for pulse, seconds in zip(PULSE, (west_seconds, north_seconds)):
                    motion.ensure_not_cancelled(stop)
                    if abs(seconds) >= .001:
                        await indi.guide_pulse(mount.url, mount.path + "connected", pulse, seconds)
                await asyncio.sleep(.5)
            else:
                await mount.slew(goal,stop,correction_deg=distance/3600,expected_pier=pier)
            actual = mount.from_driver(*await mount.current(), Time.now())
            # A TETE-to-ICRS transform retains the original observation time
            # on SkyCoord. Compare the ICRS frames without those timestamps.
            shifted_east, shifted_north = SkyCoord(initial.icrs.frame).spherical_offsets_to(
                SkyCoord(actual.icrs.frame))
            return np.array([shifted_east.arcsec,shifted_north.arcsec])

        try:
            if not live:
                _, initial_frame = await camera.first_frame(settings,allow_snapshot=True)
            try:
                position = await read_point()
            except TargetLost as exc:
                message = f"The camera could not verify {body.target.title()}: {exc}. "
                if body.slew_first:
                    message = "The mount reached the requested coordinates. " + message
                raise ValueError(message + "Check the exposure and use the full-sensor preview to locate the target before centering.") from exc
            if np.linalg.norm(position) <= body.tolerance:
                return float(np.linalg.norm(position))
            # Measure optical orientation and handedness in the current pier
            # position. Browser arrow inversion has no role in sky coordinates.
            half_width = (camera.window.width - 1) / 2
            half_height = (camera.window.height - 1) / 2
            clearance = min(half_width - abs(position[0]), half_height - abs(position[1]))
            # Leave room for both calibration moves even at an arbitrary camera angle.
            probe = min(75., 35 * scale, clearance * scale / 3)
            if probe < 3 * scale:
                raise ValueError("The target is too close to the preview edge to measure mount response. "
                                 "Use the full sensor or nudge the target inward, then center again.")
            sky_east = await move(probe, 0)
            after_east = await read_point()
            sky_north = await move(0, probe)
            after_north = await read_point()
            measured = np.column_stack((sky_east,sky_north))
            changes = np.column_stack((after_east-position,after_north-after_east))
            if abs(np.linalg.det(measured)) < probe**2*.12:
                raise ValueError("The mount did not move far enough to calibrate visual centering")
            response = changes @ np.linalg.inv(measured)
            singular = np.linalg.svd(response, compute_uv=False)*scale
            if not (.25 <= singular[-1] <= singular[0] <= 4 and singular[0]/singular[-1] < 4):
                raise ValueError("The target measurements did not agree with the mount motion. Verify the focal length and target lock")
            position = after_north
            maximum = min(360., scale*min(camera.window.width,camera.window.height)*.32)
            if selected:
                maximum = min(maximum, 55*scale)
            for _ in range(10):
                separation = float(np.linalg.norm(position))
                if separation <= body.tolerance:
                    return separation
                east,north = SolarSystemAutoCenter.correction(position,response,maximum)
                await move(east,north)
                next_position = await read_point()
                if np.linalg.norm(next_position) > separation*1.65+body.tolerance:
                    raise ValueError("The target moved away from center. The routine stopped after checking the correction")
                position = next_position
            raise ValueError(f"Visual centering stopped at {np.linalg.norm(position):.1f} px. "
                             f"The requested tolerance is {body.tolerance:g} px")
        finally:
            if not live:
                await camera.stop()


async def plate_center_body(controller, body, mount, stop):
    from .astronomy import Coordinates

    camera = acq.Camera(controller.url,body.camera)
    try:
        if "HOR_BIN" in indi.writable_vector(controller.device,"CCD_BINNING"):
            await controller.update("CCD_BINNING",{"HOR_BIN":1,"VER_BIN":1})
        await controller.update("CCD_FRAME",controller.sensor.values())
        scale = 206.265*controller.pitch/body.focal_length
        for _ in range(3):
            expected,_ = await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
            options = {"timeout":35,"downsample":1,"radius":5,"scale":scale,
                       "coordinates":Coordinates(ra=expected.ra.deg,dec=expected.dec.deg)}
            exposure = 5
            try:
                solution,stamp = await motion.probe(camera,mount,exposure,stop,lambda *args,**kwargs:None,
                                                    solve_options=options)
            except HTTPException as exc:
                if exc.status_code not in (422, 504):
                    raise
                maximum = await camera.read("exposuremax")
                exposure = min(10, maximum)
                options.update(timeout=60, radius=8, scale=None)
                solution,stamp = await motion.probe(camera,mount,exposure,stop,lambda *args,**kwargs:None,
                                                    solve_options=options)
            measured = Coordinates(ra=solution["ra_icrs_deg"],dec=solution["dec_icrs_deg"]).sky()
            target,_ = await asyncio.to_thread(topocentric,body.target,mount.location,Time(stamp)+(exposure/2)*u.s)
            separation = measured.separation(target)
            if separation.arcsec <= body.tolerance*scale:
                return separation.arcsec/scale
            if separation.deg>3:
                raise ValueError("Plate solve found a pointing error outside the solar-system correction range")
            mount_position = mount.from_driver(*await mount.current(),Time.now())
            target_now,_ = await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
            correction = mount_position.directional_offset_by(measured.position_angle(target_now),
                                                                measured.separation(target_now))
            await mount.check_target_altitude(correction)
            await mount.slew(correction,stop,correction_deg=separation.deg)
        raise ValueError("Five-second plate-solve centering did not converge")
    finally:
        await controller.stop()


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

        details = {}
        async def slew_and_center(mount, stop):
            result = await MountTrackingManager.change(url, body.mount.number, body.mode)
            if result["warning"] and body.mode == "solar":
                raise ValueError(result["warning"])
            sky, distance = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
            await mount.check_target_altitude(sky)
            # A user-selected feature already belongs to the current field.
            if body.slew_first and (body.feature_x is None or body.feature_y is None):
                requested = mount.to_driver(sky, Time.now())
                logging.getLogger(__name__).info("%s GoTo to apparent RA %.5fh Dec %.5f°",
                                                body.target,requested.ra.hour,requested.dec.deg)
                await mount.slew(sky, stop)
            if body.center:
                live = run.endpoint == (body.server,body.camera) and run.source is not None
                if live:
                    camera = run.source
                    radius = apparent_radius(body.target,distance,camera.pitch,body.focal_length)
                    error = await SolarSystemAutoCenter.center(camera,body,mount,radius,stop,live=True)
                else:
                    async with reserve_camera(acq.server_url(body.server),body.camera):
                        camera = CameraROIController(body.server,body.camera)
                        radius = apparent_radius(body.target,distance,camera.pitch,body.focal_length)
                        if body.mode != "solar" and body.feature_x is None and body.method != "feature" and shutil.which("solve-field"):
                            try:
                                error = await plate_center_body(camera,body,mount,stop)
                                details["centering_method"] = "plate solve"
                            except (ValueError,HTTPException) as exc:
                                logging.getLogger(__name__).info("Five-second plate solve unavailable: %s",exc)
                                error = await SolarSystemAutoCenter.center(camera,body,mount,radius,stop)
                        else:
                            error = await SolarSystemAutoCenter.center(camera,body,mount,radius,stop)
                details["centering_error_pixels"] = round(error,2)
        result = await acq.run_manual_motion(body.mount,target,center=slew_and_center,check_altitude=body.slew_first)
        return {**result, **details}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
