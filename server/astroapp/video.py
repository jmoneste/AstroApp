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
from pydantic import BaseModel, Field, model_validator

from . import acquisition as acq, local_indi as indi, mount_workflows as motion, security
from .video_ser import COLORS, SerWriter
from .images import bayer_at_origin, debayer, preview_white_balance, preview_white_balance_enabled
from .video_tracking import PlanetaryTracker, TargetLost, contrast_point, luminance, planet_near, limb_center, prominence_view, detail_score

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
                   "solar": {"disk", "partial", "feature", "prominence"}}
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
            if acq.coordinator.mount_job and acq.coordinator.mount_job != "video-lock":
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


class VideoGroup(BaseModel):
    filter_slot: int = Field(ge=0,le=63)
    exposure_ms: float = Field(ge=1,le=2000)
    gain: int | None = Field(default=None,ge=0)
    seconds: int = Field(ge=1,le=3600)
    count: int = Field(default=1,ge=1,le=1000)


class RecordingRequest(CameraRequest):
    seconds: int | None = Field(default=None, ge=1, le=3600)
    count: int = Field(default=1, ge=1, le=1000)
    interval_seconds: float = Field(default=0, ge=0, le=86400)
    filterwheel: int | None = Field(default=None, ge=1)
    groups: list[VideoGroup] = Field(default_factory=list,max_length=32)

    @model_validator(mode="after")
    def validate_groups(self):
        if self.groups and (self.filterwheel is None or sum(group.count for group in self.groups)>1000):
            raise ValueError("Filter sequences require an EFW and at most 1000 videos")
        return self



class GuideTuning(BaseModel):
    deadband: float = Field(default=3, ge=.5, le=50)
    averaging_seconds: float = Field(default=1, ge=.25, le=15)
    correction_fraction: float = Field(default=.7, ge=.1, le=1)


class CenterRequest(CameraRequest):
    camera: int | None = Field(default=None, ge=1)
    center: bool = False
    slew_first: bool = True
    tolerance: float = Field(default=10, ge=2, le=100)
    # Degrees around the ephemeris to search when the GoTo misses the target.
    search_radius: float = Field(default=2, ge=0, le=15)
    guide_camera: int | None = Field(default=None,ge=1)
    guide_focal_length: float | None = Field(default=None,gt=0,le=20000)
    guide_exposure_ms: float = Field(default=100,ge=1,le=2000)
    # Start closed-loop mount guiding on the target after centering.
    lock: bool = False
    guiding: GuideTuning = Field(default_factory=GuideTuning)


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

    async def start(self, settings, *, tracking_window=None):
        if not self.capable:
            raise ValueError("This driver does not expose INDI video streaming")
        if indi.vector(self.device, "CCD_EXPOSURE").state == "Busy" or indi.enabled(
            self.device, "CCD_VIDEO_STREAM", "STREAM_ON"
        ):
            raise ValueError("The camera is already exposing or streaming")
        roi = self.validate_roi(settings.roi or self.sensor)
        self.window = (tracking_window or self.sensor) if settings.track_roi else roi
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
        while not self.queue.empty():
            self.queue.get_nowait()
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
        if allow_snapshot and not settings.track_roi and not self.capable:
            await self.start_snapshots(settings)
            return self.window, await self.snapshot()
        if settings.track_roi:
            roi = self.validate_roi(settings.roi or self.sensor)
            if roi == self.sensor:
                raise ValueError("Enable ROI tracking with a custom crop smaller than the sensor")
            align_x, align_y, step_x, step_y = self.alignment()
            tried = set()
            for factor in (2, 1.5, 1.2, 1.1):
                width = min(self.width, max(roi.width, int(roi.width*factor)//step_x*step_x))
                height = min(self.height, max(roi.height, int(roi.height*factor)//step_y*step_y))
                # If a dimension reaches the native edge, retain a legal CCD_FRAME size.
                if (width,height) != (self.width,self.height):
                    width, height = width//step_x*step_x, height//step_y*step_y
                x = max(0,min(self.width-width,roi.x+(roi.width-width)//2))//align_x*align_x
                y = max(0,min(self.height-height,roi.y+(roi.height-height)//2))//align_y*align_y
                window = ROI(x=x,y=y,width=width,height=height)
                key = (x,y,width,height)
                if key in tried or (width,height)==(roi.width,roi.height):
                    continue
                tried.add(key)
                await self.stop()
                try:
                    await self.start(settings,tracking_window=window)
                    frame = await self.frame(settings.bit_depth,timeout=8)
                    self.preview_note = f"Tracking within {width} × {height} live sensor window."
                    return roi, frame
                except ValueError as err:
                    logging.getLogger(__name__).warning("ROI tracking window failed: %s",err)
            if not allow_snapshot:
                raise ValueError("The camera could not stream a tracking window for the selected ROI")
        else:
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


def ephemeris_source():
    path = Path(os.environ.get("ASTROAPP_EPHEMERIS_FILE",
                              str(Path(os.environ.get("ASTROAPP_DATA","/var/lib/astroapp"))/"ephemeris"/"de440s.bsp")))
    return str(path) if path.is_file() else "builtin"


def topocentric(body, location, stamp):
    position = get_body(body, stamp, location, ephemeris=ephemeris_source())
    apparent = position.transform_to(TETE(obstime=stamp, location=location))
    # Strip distance so an offset is applied to a sky direction rather than
    # changing the observation origin when transforming to driver coordinates.
    direction = SkyCoord(apparent.ra, apparent.dec, frame=apparent.frame.replicate_without_data()).icrs
    return direction, position.distance


def apparent_radius(body, distance, pitch, focal_length):
    km = {"sun":695700,"moon":1737.4,"mercury":2439.7,"venus":6051.8,"mars":3396.2,
          "jupiter":71492,"saturn":60268,"uranus":25559,"neptune":24764}.get(body)
    if km is None or not focal_length or distance is None:
        return None
    angular_radius = math.asin(km/distance.to_value(u.km))*206264.806
    return angular_radius/(206.265*pitch/focal_length)


def make_preview(frame, depth, bayer=None, white_balance=False):
    if white_balance:
        if bayer and frame.ndim == 2 and min(frame.shape) >= 4:
            stride = max(1, 2*int(max(frame.shape[1]/1200,frame.shape[0]/900)//2)+1)
            frame = debayer(frame[::stride,::stride],bayer)
        if frame.ndim==3 and frame.shape[-1]==3:
            frame = preview_white_balance(frame,2**depth-1)
    if np.issubdtype(frame.dtype,np.integer):
        pixels = (frame >> 8).astype(np.uint8) if depth == 16 else frame.astype(np.uint8,copy=False)
    else:
        pixels = np.clip(frame/(256 if depth==16 else 1),0,255).astype(np.uint8)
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


async def publish_pointing_preview(frame, camera, body):
    if run.task and not run.task.done():
        return
    window = camera.window
    display = frame
    x,y = window.x,window.y
    if body.roi and not body.track_roi:
        roi=body.roi
        left,top=roi.x-window.x,roi.y-window.y
        if 0<=left and 0<=top and left+roi.width<=frame.shape[1] and top+roi.height<=frame.shape[0]:
            display=frame[top:top+roi.height,left:left+roi.width]
            x,y=roi.x,roi.y
    run.preview=await asyncio.to_thread(make_preview,display,16 if display.dtype.itemsize>1 else 8,
                                        getattr(camera,"bayer",None),
                                        bool(getattr(camera,"bayer",None) or display.ndim==3) and preview_white_balance_enabled(body.camera))
    run.crop=x,y,display.shape[1],display.shape[0]
    run.version+=1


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
    completed_videos: int = 0
    total_videos: int = 1
    current_filter: str | None = None
    prominence: dict | None = None
    histogram: dict | None = None
    focus_task: asyncio.Task | None = None
    focus_stop: asyncio.Event | None = None
    focus_status: dict | None = None
    pause_until: float | None = None
    exposure_ms: float | None = None
    preview_note: str = ""
    started: float = 0
    endpoint: tuple[int,int] | None = None
    source: CameraROIController | None = None
    raw: tuple[np.ndarray,int] | None = None
    settings: RecordingRequest | None = None
    lock: "TargetLock | None" = None

    def status(self):
        result = {name:getattr(self,name) for name in
                  ("state","error","tracking","frames","dropped","fps","version","last_file","crop","position","mode","recording","preview_note","exposure_ms","completed_videos","total_videos","pause_until","current_filter")}
        result["lock"] = self.lock.status() if self.lock else None
        result["prominence"] = self.prominence
        result["histogram"] = self.histogram
        result["focus"] = self.focus_status
        return result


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
    groups = settings.groups if record else []
    group_index = group_completed = 0
    filter_owned = False
    filter_label = None
    original_settings = settings
    last_limb_check = last_histogram = 0.
    limb = None

    async def configure_group():
        nonlocal settings, filter_label
        if not groups:
            return
        group = groups[group_index]
        run.state = "Changing filter"
        _, name, _ = await acq.prepare_filter(acq.server_url(settings.server), settings.filterwheel, group.filter_slot, run.stop)
        if name.strip().upper() == "NONE":
            raise ValueError("An empty EFW slot cannot be used in a filter sequence")
        run.current_filter = name
        filter_label = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:64]
        settings = original_settings.model_copy(update={"seconds":group.seconds,"count":group.count,"exposure_ms":group.exposure_ms,"gain":group.gain})

    def recording_name():
        return settings.target + ("_"+filter_label if filter_label else "")

    try:
        async with reserve_camera(acq.server_url(settings.server), settings.camera):
            try:
                if groups:
                    async with acq.coordinator.controls:
                        if acq.coordinator.active or acq.coordinator.mount_job or acq.coordinator.video_filterwheel is not None or not await acq.coordinator.accessories_idle():
                            raise ValueError("Wait for active filter or focus operations to finish")
                        acq.coordinator.video_filterwheel = settings.filterwheel
                        filter_owned = True
                    await configure_group()
                camera = CameraROIController(settings.server, settings.camera)
                run.endpoint, run.source = (settings.server,settings.camera), camera
                radius = None
                if settings.mount and settings.focal_length:
                    mount = motion.Mount(acq.server_url(settings.mount.server_id), settings.mount)
                    _, distance = await asyncio.to_thread(topocentric, settings.target, mount.location, Time.now())
                    radius = apparent_radius(settings.target, distance, camera.pitch, settings.focal_length)
                if settings.track_roi and settings.method in {"disk","partial","prominence"} and radius is None:
                    raise ValueError("A valid observing site and focal length are required for limb tracking")
                if record:
                    path, root, relative = record_path(recording_name(), stack)
                    storage_space(path.parent)
                roi, first = await camera.first_frame(settings,allow_snapshot=not record)
                run.state = "Recording" if record else "Snapshot Preview" if camera.snapshotting else "Preview"
                run.exposure_ms = settings.exposure_ms
                run.preview_note = camera.preview_note
                ready.set_result(None)
                begin = time.monotonic()
                segment_start = begin
                record_after = begin
                last_preview = last_disk_check = begin-2
                position = None
                while not run.stop.is_set() and (record or settings.seconds is None or time.monotonic()-begin < settings.seconds):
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
                            run.position = (position[0]+camera.window.x,position[1]+camera.window.y)
                            run.tracking = f"Locked at {run.position[0]:.1f}, {run.position[1]:.1f} px"
                        except TargetLost as exc:
                            run.position = None
                            run.tracking = str(exc)
                    if settings.track_roi:
                        local_roi = roi.model_copy(update={"x":max(0,roi.x-camera.window.x),"y":max(0,roi.y-camera.window.y)})
                        cropped, x, y = crop_at(local_roi, frame, position)
                        x += camera.window.x
                        y += camera.window.y
                    else:
                        cropped, x, y = frame, camera.window.x, camera.window.y
                    if record and now >= record_after:
                        if writer is not None and settings.seconds is not None and now-segment_start >= settings.seconds:
                            if await asyncio.to_thread(writer.close):
                                run.last_root, run.last_file = root, relative
                                run.completed_videos += 1
                                group_completed += 1
                            writer = None
                            stack.close()
                            if run.completed_videos >= run.total_videos:
                                break
                            if groups and group_completed >= settings.count:
                                group_index += 1
                                group_completed = 0
                                await camera.stop()
                                run.raw = None
                                await configure_group()
                                roi, first = await camera.first_frame(settings,allow_snapshot=False)
                                run.exposure_ms = settings.exposure_ms
                                tracker = PlanetaryTracker()
                                position = None
                            # Start the full pause after the SER has been finalized.
                            record_after = time.monotonic() + settings.interval_seconds
                            run.pause_until = time.time() + settings.interval_seconds if settings.interval_seconds else None
                            if settings.interval_seconds:
                                run.state = "Waiting between videos"
                            path = None
                            continue
                        if path is None:
                            path, root, relative = record_path(recording_name(), stack)
                            storage_space(path.parent)
                        if now-last_disk_check >= 1:
                            acq.check_storage_mount()
                            storage_space(path.parent)
                            last_disk_check = now
                        if writer is None:
                            run.pause_until = None
                            run.state = "Recording"
                            segment_start = time.monotonic()
                            color = "RGB" if cropped.ndim == 3 else camera.bayer
                            writer = await asyncio.to_thread(SerWriter, path, roi.width, roi.height,
                                                             settings.bit_depth, color, camera.name)
                        await asyncio.to_thread(writer.write, cropped, stamp)
                    run.frames += 1
                    run.dropped = camera.dropped
                    if show:
                        run.crop = x,y,roi.width,roi.height
                        depth = 16 if cropped.dtype.itemsize>1 else 8
                        if now-last_histogram >= 1:
                            data = luminance(cropped[::5,::5])
                            counts,_ = np.histogram(data,bins=64,range=(0,2**depth))
                            run.histogram = {"bins":counts.tolist(),"clipped_percent":round(100*float(np.mean(data>=2**depth-1)),2)}
                            last_histogram = now
                        display = cropped
                        prominence = run.prominence
                        if settings.mode == "solar" and prominence and prominence["enabled"] and radius:
                            if now-last_limb_check >= 1:
                                try:
                                    (cx,cy), fitted = await asyncio.to_thread(limb_center,luminance(frame),radius,True)
                                    limb = (cx,cy,fitted)
                                    prominence["limb"] = [limb[0]+camera.window.x,limb[1]+camera.window.y,limb[2]]
                                except TargetLost:
                                    limb = None
                                    prominence["limb"] = None
                                last_limb_check = now
                            if limb:
                                with suppress(TargetLost):
                                    display = await asyncio.to_thread(prominence_view,cropped,limb[0]+camera.window.x-x,
                                        limb[1]+camera.window.y-y,limb[2],gamma=prominence["gamma"],disk_level=prominence["disk_level"])
                        if display is cropped:
                            run.preview = await asyncio.to_thread(make_preview,cropped,depth,camera.bayer,preview_white_balance_enabled(settings.camera))
                        else:
                            run.preview = await asyncio.to_thread(make_preview,display,8)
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
                            run.completed_videos += 1
        run.state = "Completed"
    except Exception as exc:
        logging.getLogger(__name__).exception("Video acquisition failed")
        run.state = "Error"
        run.error = str(exc)
        if not ready.done():
            ready.set_exception(exc)
    finally:
        run.endpoint = run.source = run.raw = None
        run.pause_until = None
        if filter_owned:
            acq.coordinator.video_filterwheel = None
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


async def begin_capture(kind, settings):
    if run.task and not run.task.done():
        raise ValueError("Stop the active video session first")
    if kind == "record" and not settings.groups and settings.count > 1 and settings.seconds is None:
        raise ValueError("Set a duration for each video in the sequence")
    run.stop = asyncio.Event()
    run.state, run.error, run.tracking, run.mode = "Starting", "", "", settings.mode
    run.preview_note = ""
    run.exposure_ms = None
    run.frames = run.dropped = 0
    run.position = run.crop = run.preview = run.fps = None
    run.feature = ((settings.feature_x, settings.feature_y)
                   if settings.feature_x is not None and settings.feature_y is not None else None)
    run.completed_videos, run.total_videos = 0, sum(group.count for group in settings.groups) if kind=="record" and settings.groups else settings.count
    run.current_filter = None
    run.histogram = None
    run.prominence = None
    run.pause_until = None
    run.recording = kind == "record"
    run.settings = settings
    ready = asyncio.get_running_loop().create_future()
    run.task = asyncio.create_task(acquire(settings,run.recording,ready))
    await asyncio.shield(ready)
    return run.status()


@router.post("/start/{kind}")
async def start(kind: Literal["preview","record"], settings: RecordingRequest, digest=Depends(security.require_session)):
    try:
        settings.verify(digest)
        async with start_lock:
            return await begin_capture(kind,settings)
    except (ValueError,OSError) as exc:
        raise HTTPException(409,str(exc)) from exc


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
        if run.settings is not None:
            run.settings = run.settings.model_copy(update={"exposure_ms":body.exposure_ms})
        return {"exposure_ms":run.exposure_ms}


class Feature(BaseModel):
    x: float = Field(ge=0)
    y: float = Field(ge=0)


@router.post("/feature")
async def feature(body: Feature):
    if run.state not in {"Preview","Snapshot Preview","Recording","Waiting between videos"}:
        raise HTTPException(409, "Start video preview first")
    run.feature = body.x, body.y
    return {"queued": True}


class ProminenceSettings(BaseModel):
    enabled: bool
    gamma: float = Field(default=.45,ge=.2,le=1.5)
    disk_level: float = Field(default=0,ge=0,le=1)
    solar_permit: str | None = None


@router.put("/prominence")
async def set_prominence(body: ProminenceSettings,digest=Depends(security.require_session)):
    require_solar_http("solar",body.solar_permit,digest)
    if run.mode!="solar" or run.source is None or run.settings is None or not run.settings.focal_length or not run.settings.mount:
        raise HTTPException(409,"Start a solar preview with the observing site and focal length configured")
    run.prominence=body.model_dump(exclude={"solar_permit"}) | {"limb":None}
    return run.prominence


class VideoFocusRequest(BaseModel):
    server: int = Field(ge=1)
    camera: int = Field(ge=1)
    focuser: int = Field(ge=1)
    step: int = Field(default=30,ge=1,le=10000)
    steps_each_side: int = Field(default=3,ge=2,le=6)
    frames: int = Field(default=5,ge=3,le=20)
    backlash: int = Field(default=0,ge=0,le=10000)
    method: Literal["edges","fourier"] = "edges"
    feature_x: float | None = Field(default=None,ge=0)
    feature_y: float | None = Field(default=None,ge=0)
    solar_permit: str | None = None


async def focus_video(body, device, origin, source, stop):
    status = run.focus_status
    low,high = origin-body.step*body.steps_each_side,origin+body.step*body.steps_each_side
    chosen_center = None
    fixed_width = None

    async def score():
        nonlocal chosen_center, fixed_width
        values = []
        stamp = time.time_ns()
        deadline = time.monotonic()+max(12,body.frames*(run.exposure_ms or 0)/1000+7)
        while len(values)<body.frames:
            motion.ensure_not_cancelled(stop)
            if run.source is not source or time.monotonic()>deadline:
                raise ValueError("No fresh video frames arrived for autofocus")
            raw = run.raw
            if not raw or raw[1]<=stamp:
                await asyncio.sleep(.04)
                continue
            image,stamp = raw
            gray = luminance(image)
            if chosen_center is None:
                if body.feature_x is not None and body.feature_y is not None:
                    chosen_center=(body.feature_x-source.window.x,body.feature_y-source.window.y)
                elif run.mode=="planetary":
                    chosen_center=await asyncio.to_thread(centroid,gray)
                else:
                    chosen_center=await asyncio.to_thread(contrast_point,gray)
                fixed_width=min(160,min(gray.shape)//2)
            x,y=map(round,chosen_center)
            x=max(0,min(gray.shape[1]-2,x))
            y=max(0,min(gray.shape[0]-2,y))
            left,top=max(0,x-fixed_width),max(0,y-fixed_width)
            patch=image[top:y+fixed_width+1,left:x+fixed_width+1]
            def measure():
                bayer=getattr(source,"bayer",None)
                if bayer and patch.ndim==2:
                    return detail_score(debayer(patch,bayer_at_origin(0,0,left,top,bayer)),body.method)
                return detail_score(patch,body.method)
            values.append(await asyncio.to_thread(measure))
        return float(np.median(values))

    try:
        baseline=await score()
        if baseline<=0:
            raise ValueError("The focus region has too little contrast. Select a visible limb or surface detail")
        for position in range(high,low-1,-body.step):
            if position==high and body.backlash:
                await device.move(high+body.backlash,stop)
            await device.move(position,stop)
            status.update(state="Measuring",position=position)
            status["samples"].append({"position":position,"score":await score()})
        ordered=sorted(status["samples"],key=lambda item:item["position"])
        peak=max(range(len(ordered)),key=lambda i:ordered[i]["score"])
        if peak in (0,len(ordered)-1):
            raise ValueError("The focus peak is outside the sweep. Adjust rough focus or the step size")
        best=ordered[peak]
        if best["score"] < 1.03*max(ordered[0]["score"],ordered[-1]["score"]):
            raise ValueError("The video detail curve has no distinct focus peak")
        left,right=ordered[peak-1]["score"],ordered[peak+1]["score"]
        curvature=left-2*best["score"]+right
        offset=float(np.clip(.5*(left-right)/curvature,-.5,.5)) if curvature<0 else 0.
        fitted=round(best["position"]+offset*body.step)
        for position in dict.fromkeys((fitted,best["position"])):
            await device.move(high+body.backlash,stop)
            await device.move(position,stop)
            verified=await score()
            if verified>=max(.85*best["score"],.90*baseline):
                status.update(state="Completed",position=position,best=position,verification=verified)
                return
        raise ValueError("The verification frames did not confirm the focus peak")
    except Exception as exc:
        status.update(state="Stopped" if stop.is_set() else "Failed", error=str(exc))
        try:
            await device.move(origin,asyncio.Event())
            status["position"]=origin
        except Exception as restore:
            status["error"] += f" · Could not restore focus: {restore}"
    finally:
        acq.coordinator.manual_focus_moves.pop((device.url,device.base),None)


@router.post("/autofocus",status_code=202)
async def start_video_focus(body: VideoFocusRequest,digest=Depends(security.require_session)):
    from .focus import FocusDevice
    if run.state not in {"Preview","Snapshot Preview"} or run.source is None or run.endpoint!=(body.server,body.camera):
        raise HTTPException(409,"Start a live preview on the selected camera before autofocusing")
    require_solar_http(run.mode,body.solar_permit,digest)
    coordinator=acq.coordinator
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job not in {None,"video-lock"} or not await coordinator.accessories_idle():
            raise HTTPException(409,"Wait for active acquisition, focus and pointing operations")
        if run.focus_task and not run.focus_task.done():
            raise HTTPException(409,"Video autofocus is already running")
        device=FocusDevice(acq.server_url(body.server),body.focuser,None)
        try:
            origin=await device.initialize()
            span=body.step*body.steps_each_side
            if origin-span<device.minimum or origin+span+body.backlash>device.maximum:
                raise ValueError("The focus sweep exceeds focuser travel")
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        run.focus_stop=asyncio.Event()
        coordinator.manual_focus_moves[(device.url,device.base)]=run.focus_stop
        run.focus_status={"state":"Preparing","samples":[],"position":origin}
        run.focus_task=asyncio.create_task(focus_video(body,device,origin,run.source,run.focus_stop))
    return run.focus_status


@router.post("/autofocus/stop")
async def stop_video_focus():
    if run.focus_stop:
        run.focus_stop.set()
    return {"state":"Stopping"}


async def shutdown():
    if run.focus_stop:
        run.focus_stop.set()
    if run.focus_task and not run.focus_task.done():
        await run.focus_task
    await stop_lock()
    if run.stop:
        run.stop.set()
    if run.task and not run.task.done():
        with suppress(Exception):
            await run.task


@router.post("/stop")
async def stop():
    if run.focus_stop:
        run.focus_stop.set()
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
    async def move_offset(mount, east, north, stop, pier=None):
        motion.ensure_not_cancelled(stop)
        distance = math.hypot(east,north)
        initial = SkyCoord(mount.from_driver(*await mount.current(),Time.now()).icrs.frame)
        goal = initial.directional_offset_by(math.atan2(east,north)*u.rad,distance*u.arcsec)
        await mount.check_target_altitude(goal)
        from .guiding import PULSE
        rates = None
        if distance <= 18 and abs(initial.dec.deg)<80:
            with suppress(ValueError,KeyError):
                controls = await mount.read("motioncontrols")
                candidate = controls.get("axis_guide_rates",{})
                _,device,_,_ = indi.selected(mount.url,mount.path+"connected")
                if (await mount.read("tracking")
                        and all(isinstance(candidate.get(axis),(float,int)) and candidate[axis]>0 for axis in ("ra","dec"))
                        and all({positive,negative}<=indi.writable_vector(device,field).keys()
                                for field,positive,negative in PULSE)):
                    rates=candidate
        if rates:
            if pier is not None and await mount.read("sideofpier")!=pier:
                raise ValueError("Mount pier side changed during centering")
            seconds=(-east/(15.041*rates["ra"]*math.cos(initial.dec.rad)),north/(15.041*rates["dec"]))
            for pulse,duration in zip(PULSE,seconds):
                motion.ensure_not_cancelled(stop)
                if abs(duration)>=.001:
                    await indi.guide_pulse(mount.url,mount.path+"connected",pulse,duration)
            await asyncio.sleep(.5)
        else:
            await mount.slew(goal,stop,correction_deg=distance/3600,expected_pier=pier)
        actual=SkyCoord(mount.from_driver(*await mount.current(),Time.now()).icrs.frame)
        shifted_east,shifted_north=initial.spherical_offsets_to(actual)
        return np.array([shifted_east.arcsec,shifted_north.arcsec])

    @staticmethod
    async def center(camera, body, mount, radius, stop, live=False, details=None):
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
        last_point = None
        async def read_point():
            nonlocal initial_frame,last_point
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
            if not live:
                await publish_pointing_preview(frame,camera,body)
            image = await asyncio.to_thread(luminance, frame)
            if selected:
                if tracker.template is None:
                    tracker.lock(image,body.feature_x-camera.window.x,body.feature_y-camera.window.y)
                x, y = await asyncio.to_thread(tracker.feature, image)
            else:
                x, y = await asyncio.to_thread(tracker.measure, image, body.method, radius)
            # When a user framed a smaller live ROI they are centering in
            # that active sensor window. Full sensor is the default.
            desired = ((image.shape[1]-1)/2,(image.shape[0]-1)/2)
            if not live and body.roi and not body.track_roi:
                desired = (body.roi.x+(body.roi.width-1)/2-camera.window.x,
                           body.roi.y+(body.roi.height-1)/2-camera.window.y)
            last_point=np.array([x,y])
            return last_point-np.array(desired)

        async def move(east,north):
            return await SolarSystemAutoCenter.move_offset(mount,east,north,stop,pier)

        async def steady():
            # Median of three frames resists seeing while calibrating.
            points=[await read_point() for _ in range(3)]
            last=last_point.copy()
            result=np.median(points,axis=0)
            last_point[:]=last+(result-points[-1])
            return result

        try:
            if not live:
                _, initial_frame = await camera.first_frame(settings,allow_snapshot=True)
            try:
                position = await read_point()
            except TargetLost as exc:
                if body.slew_first and body.method in {"disk","partial","prominence"} and radius and not selected:
                    # At long focal length a correctly pointed camera can be
                    # entirely inside the disk. Probe the predicted limb first.
                    origin = SkyCoord(mount.from_driver(*await mount.current(),Time.now()).icrs.frame)
                    spacing = min(1800.,max(radius*scale,min(camera.window.width,camera.window.height)*scale*.55))
                    position = None
                    for angle in (0,90,180,270,45,135,225,315):
                        motion.ensure_not_cancelled(stop)
                        goal = origin.directional_offset_by(angle*u.deg,spacing*u.arcsec)
                        await mount.check_target_altitude(goal)
                        await mount.slew(goal,stop,correction_deg=spacing/3600,expected_pier=pier)
                        try:
                            position=await read_point()
                            break
                        except TargetLost:
                            continue
                    if position is None:
                        # Return to the ephemeris pointing after a bounded
                        # search instead of leaving the mount at a failed probe.
                        await mount.slew(origin,stop,correction_deg=spacing/3600,expected_pier=pier)
                        raise ValueError(f"No coherent {body.target} limb was visible in the nearby search fields. "
                                         "Check exposure, focus and focal length.") from exc
                else:
                    message = f"The camera could not verify {body.target.title()}: {exc}. "
                    if body.slew_first:
                        message = "The mount reached the requested coordinates. " + message
                    raise ValueError(message + "Check the exposure and use the full-sensor preview to locate the target before centering.") from exc
            if np.linalg.norm(position) <= body.tolerance:
                position = await read_point()
                if np.linalg.norm(position) <= body.tolerance:
                    return float(np.linalg.norm(position))
            # Measure optical orientation and handedness in the current pier
            # position. Browser arrow inversion has no role in sky coordinates.
            half_width = (camera.window.width - 1) / 2
            half_height = (camera.window.height - 1) / 2
            clearance = min(half_width - abs(last_point[0]-half_width),
                            half_height - abs(last_point[1]-half_height))
            if body.method in {"disk","partial","prominence"} and not selected:
                clearance = max(clearance, min(half_width,half_height)*.22)
            # Leave room for both calibration moves even at an arbitrary camera angle.
            # A larger probe resists seeing at very long focal lengths.
            probe = min(75., 80 * scale, clearance * scale / 3)
            if probe < 3 * scale:
                raise ValueError("The target is too close to the preview edge to measure mount response. "
                                 "Use the full sensor or nudge the target inward, then center again.")
            position = await steady()
            sky_east = await move(probe, 0)
            after_east = await steady()
            sky_north = await move(0, probe)
            after_north = await steady()
            measured = np.column_stack((sky_east,sky_north))
            changes = np.column_stack((after_east-position,after_north-after_east))
            if abs(np.linalg.det(measured)) < probe**2*.12:
                raise ValueError("The mount did not move far enough to calibrate visual centering")
            response = changes @ np.linalg.inv(measured)
            singular = np.linalg.svd(response, compute_uv=False)*scale
            if not (.25 <= singular[-1] <= singular[0] <= 4 and singular[0]/singular[-1] < 4):
                raise ValueError("The target measurements did not agree with the mount motion. Verify the focal length and target lock")
            if details is not None:
                details["_calibration"] = LockCalibration(response, pier, scale, time.monotonic())
            position = after_north
            maximum = min(360., scale*min(camera.window.width,camera.window.height)*.32)
            desired = last_point-position
            far_corner = max(math.hypot(x-desired[0],y-desired[1]) for x in (0,camera.window.width-1)
                             for y in (0,camera.window.height-1))
            fills_sensor = (body.method in {"disk","partial","prominence"} and not selected and radius
                            and radius > far_corner*1.03)
            if fills_sensor:
                # When there cannot be a visible limb at center, transfer the
                # measured limb offset in a single calibrated mount movement.
                maximum=min(1800.,max(maximum,scale*np.linalg.norm(position)*1.3))
            if selected:
                maximum = min(maximum, 55*scale)
            for _ in range(10):
                separation = float(np.linalg.norm(position))
                if separation <= body.tolerance:
                    return separation
                east,north = SolarSystemAutoCenter.correction(position,response,maximum)
                actual = await move(east,north)
                try:
                    next_position = await read_point()
                except TargetLost:
                    projected = position + response @ actual
                    # The expected absence of the limb is distinct from
                    # visual confirmation. Bound and verify any remaining
                    # correction with the measured mount response.
                    if fills_sensor and np.linalg.norm(projected) < radius-far_corner:
                        for _ in range(3):
                            if np.linalg.norm(projected)<=body.tolerance:
                                if details is not None:
                                    details["centering_method"]="limb-derived center; verified mount offset (disk fills sensor)"
                                    details["estimated_center"]=True
                                return float(np.linalg.norm(projected))
                            east,north=SolarSystemAutoCenter.correction(projected,response,maximum)
                            actual=await move(east,north)
                            projected+=response@actual
                    raise ValueError("The target contour was lost before the final center could be verified")
                if np.linalg.norm(next_position) > separation*1.65+body.tolerance:
                    raise ValueError("The target moved away from center. The routine stopped after checking the correction")
                position = next_position
            raise ValueError(f"Visual centering stopped at {np.linalg.norm(position):.1f} px. "
                             f"The requested tolerance is {body.tolerance:g} px")
        finally:
            if not live:
                await camera.stop()


async def plate_center_body(controller, body, mount, stop, details=None):
    from astropy.io import fits
    from astropy.wcs import WCS
    from .astronomy import Coordinates

    camera = acq.Camera(controller.url,body.camera)
    logger = logging.getLogger("uvicorn.error")
    if not shutil.which("solve-field"):
        raise ValueError("Install Astrometry.net before planetary GoTo")
    scale = 206.265*controller.pitch/body.focal_length
    roi = controller.validate_roi(body.roi) if body.roi and not body.track_roi else controller.sensor
    desired_pixel = np.array([roi.x+(roi.width-1)/2,roi.y+(roi.height-1)/2])
    maximum = await camera.read("exposuremax")
    minimum = await camera.read("exposuremin")
    fov_arcmin=scale*min(controller.width,controller.height)/60
    gain_field = None
    original_gain = body.gain
    high_gain = None
    with suppress(ValueError,KeyError,AttributeError):
        gain_field,gain_member=indi.camera_control(controller.device,"gain")
        original_gain=body.gain if body.gain is not None else await camera.read("gain")
        limits=await camera.read("gainlimits",optional=True)
        if limits and original_gain is not None:
            high_gain=round(min(limits[1],max(original_gain,limits[0]+.75*(limits[1]-limits[0]))))

    async def prepare(gain):
        if "HOR_BIN" in indi.writable_vector(controller.device,"CCD_BINNING"):
            await controller.update("CCD_BINNING",{"HOR_BIN":1,"VER_BIN":1})
        await controller.update("CCD_FRAME",controller.sensor.values())
        if gain_field and gain is not None:
            await controller.update(gain_field,{gain_member:gain})

    async def solve_field(expected, attempts):
        for index,(exposure,timeout,radius,scale_hint) in enumerate(attempts):
            motion.ensure_not_cancelled(stop)
            await prepare(high_gain if index and high_gain is not None else original_gain)
            seconds=min(maximum,max(minimum,exposure))
            options={"timeout":timeout,"downsample":1,"radius":radius,"scale":scale_hint,
                     "coordinates":Coordinates(ra=expected.ra.deg,dec=expected.dec.deg),
                     "narrowband":index>0}
            try:
                solution,stamp=await motion.probe(camera,mount,seconds,stop,lambda *args,**kwargs:None,
                                                  solve_options=options,minimum_stars=4)
                return solution,stamp,seconds
            except HTTPException as exc:
                if exc.status_code not in (422,504):
                    raise
                logger.warning("%s star-field solve at %.1fs failed: %s",body.target,seconds,exc.detail)
        return None

    async def verify_disk(wcs, solution, distance, *, nearby=False):
        measured_scale=float(np.mean(solution["scale_arcsec_per_pixel"]))
        planet_radius=apparent_radius(body.target,distance,controller.pitch,206.265*controller.pitch/measured_scale)
        settings=body.model_copy(update={"roi":None,"track_roi":False,"gain":original_gain})
        await controller.start_snapshots(settings)
        try:
            for ms in dict.fromkeys([body.exposure_ms,max(50,body.exposure_ms),max(250,body.exposure_ms),2000]):
                motion.ensure_not_cancelled(stop)
                controller.snapshot_exposure=max(minimum,min(maximum,ms/1000))
                pixels,_=await controller.snapshot(timeout=controller.snapshot_exposure+12)
                if nearby:
                    prediction=desired_pixel
                    # A separately solved field established the pointing. A
                    # resolved disk can tolerate a somewhat larger initial
                    # offset than an unresolved planet.
                    search_tolerance=max(body.tolerance,25 if (planet_radius or 0)>=4 else 12)
                else:
                    current_target,_=await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
                    prediction=wcs.world_to_pixel(current_target)
                    search_tolerance=body.tolerance
                try:
                    detected=await asyncio.to_thread(planet_near,luminance(pixels),prediction,planet_radius,search_tolerance)
                except TargetLost:
                    continue
                await publish_pointing_preview(pixels,controller,body)
                return detected
            return None
        finally:
            await controller.stop()

    async def transfer(desired_sky, target):
        separation=desired_sky.separation(target)
        if separation.deg>20:
            raise ValueError("Plate solve found a pointing error outside the planetary search radius")
        angle=desired_sky.position_angle(target).rad
        await SolarSystemAutoCenter.move_offset(mount,separation.arcsec*math.sin(angle),
                                                separation.arcsec*math.cos(angle),stop)

    async def nearby_recovery():
        # A planet against a nearly empty field may have no catalog quad at
        # all. Solve a nearby star field to establish the pointing error,
        # then bring the independently calculated ephemeris onto the sensor.
        origin=SkyCoord(mount.from_driver(*await mount.current(),Time.now()).icrs.frame)
        spacing=min(1.2,max(.35,fov_arcmin/60*2.5))
        pier=None
        with suppress(ValueError):
            observed=await mount.read("sideofpier")
            if observed in (0,1):
                pier=observed
        try:
            for angle in (0,90,180,270):
                motion.ensure_not_cancelled(stop)
                field=origin.directional_offset_by(angle*u.deg,spacing*u.deg)
                await mount.check_target_altitude(field)
                await mount.slew(field,stop,correction_deg=spacing,expected_pier=pier)
                solved=await solve_field(field,((5,30,3,scale),(15,60,5,scale)))
                if solved is None:
                    continue
                solution,_,_=solved
                wcs=WCS(fits.Header(solution["wcs"])).celestial
                desired_sky=wcs.pixel_to_world(*desired_pixel).icrs
                target,distance=await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
                logger.info("%s centering using solved nearby star field %.5f°, %.5f°",
                            body.target,desired_sky.ra.deg,desired_sky.dec.deg)
                await transfer(desired_sky,target)
                # The nearby WCS provides camera orientation. Every final
                # correction still requires a fresh source at the ephemeris.
                for _ in range(4):
                    detected=await verify_disk(wcs,solution,distance,nearby=True)
                    if detected is None:
                        break
                    residual=float(np.linalg.norm(detected-desired_pixel))
                    if residual<=body.tolerance:
                        if details is not None:
                            details["centering_method"]="nearby star-field plate solve and planetary image verification"
                        return residual
                    await transfer(desired_sky,wcs.pixel_to_world(*detected).icrs)
        finally:
            await controller.stop()
        await mount.slew(origin,stop,expected_pier=pier)
        raise ValueError("The planet could not be verified after nearby star-field plate solving. "
                         "Check focus, filter and exposure. The mount returned to its initial ephemeris pointing.")

    try:
        for iteration in range(5):
            motion.ensure_not_cancelled(stop)
            expected,_=await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
            solved=await solve_field(expected,((5,40,5,scale),(10,75,12,scale),(20,100,20,None)))
            if solved is None:
                if body.slew_first:
                    return await nearby_recovery()
                raise ValueError(f"Planetary plate solve failed for the {fov_arcmin:.1f} arcmin field. "
                                 "Check focus, filter, gain, stars and installed small-field indexes.")
            solution,stamp,seconds=solved
            wcs=WCS(fits.Header(solution["wcs"])).celestial
            target,distance=await asyncio.to_thread(topocentric,body.target,mount.location,Time(stamp)+(seconds/2)*u.s)
            desired_sky=wcs.pixel_to_world(*desired_pixel).icrs
            target_pixel=np.array(wcs.world_to_pixel(target),dtype=float)
            error=float(np.linalg.norm(target_pixel-desired_pixel))
            logger.info("%s solved field iteration %s: ephemeris pixel %.1f, %.1f, residual %.2f px",
                        body.target,iteration+1,*target_pixel,error)
            if not np.isfinite(error):
                raise ValueError("The planet is outside the solvable camera projection")
            if error<=body.tolerance:
                detected=await verify_disk(wcs,solution,distance)
                if detected is None:
                    raise ValueError("The star-field solution reached the planet's ephemeris, but no planetary disk "
                                     "was detected at that location. Check the filter, focus and exposure.")
                residual=float(np.linalg.norm(detected-desired_pixel))
                if residual<=body.tolerance:
                    logger.info("%s verified on short exposure: %.2f px from center",body.target,residual)
                    return residual
                target=wcs.pixel_to_world(*detected).icrs
            else:
                target,_=await asyncio.to_thread(topocentric,body.target,mount.location,Time.now())
            await transfer(desired_sky,target)
        raise ValueError("Planetary centering did not converge within the requested pixel tolerance")
    finally:
        await controller.stop()


def stop_lock_sync():
    lock = run.lock
    if lock:
        lock.stop.set()
    return lock


async def stop_lock():
    lock = stop_lock_sync()
    if lock and lock.task and not lock.task.done():
        await asyncio.gather(lock.task, return_exceptions=True)


@router.post("/point")
async def point(body: CenterRequest, digest=Depends(security.require_session)):
    try:
        body.verify(digest)
        tracking_method=body.method
        if body.slew_first and body.mode in {"lunar","solar"} and body.feature_x is None:
            body = body.model_copy(update={"method":"disk"})
        if body.mount is None:
            raise ValueError("Select a connected mount and observing location")
        if body.center and (not body.focal_length or body.camera is None):
            raise ValueError("Connect a video camera and enter the effective focal length before visual centering")
        if body.guide_camera is not None and (body.guide_camera==body.camera or body.mode=="solar" or not body.guide_focal_length):
            raise ValueError("Finder assist requires a separate aligned camera and focal length and is unavailable for solar pointing")
        if body.lock and not body.center:
            raise ValueError("Target lock needs visual centering")
        url = acq.server_url(body.mount.server_id)
        if run.focus_task and not run.focus_task.done():
            raise ValueError("Stop video autofocus before pointing the mount")
        # The lock owns the mount; release it before any GoTo or centering.
        await stop_lock()

        async def target(mount):
            sky, _ = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
            return sky

        details = {}
        def progress(message):
            run.tracking = message

        async def slew_and_center(mount, stop):
            result = await MountTrackingManager.change(url, body.mount.number, body.mode)
            if result["warning"] and body.mode == "solar":
                raise ValueError(result["warning"])
            sky, distance = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
            await mount.check_target_altitude(sky)
            # A user-selected feature already belongs to the current field.
            if body.slew_first and (body.feature_x is None or body.feature_y is None):
                goal = mount.corrected(sky)
                requested = mount.to_driver(goal, Time.now())
                logging.getLogger("uvicorn.error").info("%s GoTo to apparent RA %.5fh Dec %.5f° using %s%s",
                                                body.target,requested.ra.hour,requested.dec.deg,
                                                "JPL DE440s" if ephemeris_source()!="builtin" else "approximate built-in ephemeris",
                                                " with app pointing offset" if goal is not sky else "")
                progress(f"Slewing to {body.target.title()}")
                await mount.slew(goal, stop)
            if body.center:
                live = run.endpoint == (body.server,body.camera) and run.source is not None
                if live:
                    camera = run.source
                    radius = apparent_radius(body.target,distance,camera.pitch,body.focal_length)
                    error = await SolarSystemAutoCenter.center(camera,body,mount,radius,stop,live=True,details=details)
                    details.setdefault("centering_method","visible disk limb" if body.feature_x is None else "surface feature")
                else:
                    async with reserve_camera(acq.server_url(body.server),body.camera):
                        camera = CameraROIController(body.server,body.camera)
                        radius = apparent_radius(body.target,distance,camera.pitch,body.focal_length)
                        if body.slew_first and (body.feature_x is None or body.feature_y is None):
                            from .body_search import locate_and_center
                            error = await locate_and_center(camera,body,mount,stop,details,progress)
                            details.setdefault("centering_method","planetary disk" if body.mode=="planetary"
                                               else "visible disk limb")
                        else:
                            error = await SolarSystemAutoCenter.center(camera,body,mount,radius,stop,details=details)
                            details.setdefault("centering_method","planetary disk" if body.mode=="planetary" else
                                               "visible disk limb" if body.feature_x is None else "surface feature")
                details["centering_error_pixels"] = round(error,2)
        # An active preview is paused for full-sensor acquisition and
        # restarted with the same settings once pointing ends.
        async with start_lock:
            resume = None
            requires_full_sensor = body.center and (body.mode=="planetary" or body.slew_first)
            if requires_full_sensor and run.endpoint == (body.server,body.camera) and run.task and not run.task.done():
                if run.recording:
                    raise HTTPException(409,"Stop recording before GoTo and center")
                resume = run.settings
                run.stop.set()
                await asyncio.shield(run.task)
            run.tracking = ""
            try:
                result = await acq.run_manual_motion(body.mount,target,center=slew_and_center,check_altitude=body.slew_first)
            finally:
                if resume:
                    try:
                        await begin_capture("preview",resume.model_copy(update={"seconds":None,
                            **({"feature_x":None,"feature_y":None} if body.slew_first else {})}))
                    except (ValueError,OSError) as exc:
                        details["preview_warning"] = str(exc)
                        logging.getLogger("uvicorn.error").warning("Could not resume video preview: %s",exc)
            calibration = details.pop("_calibration", None)
            if calibration is not None and body.camera is not None:
                calibration.mount_identity = body.mount.identity
                CALIBRATIONS[(body.server, body.camera)] = calibration
            if body.lock:
                try:
                    if not (run.task and not run.task.done() and run.endpoint == (body.server, body.camera)):
                        fields = RecordingRequest.model_fields.keys()
                        await begin_capture("preview", RecordingRequest(**{key: value for key, value in
                            body.model_dump().items() if key in fields}|{"seconds": None, "feature_x": None, "feature_y": None}))
                    details["lock"] = start_target_lock(LockRequest(
                        server=body.server, camera=body.camera, mount=body.mount, mode=body.mode, target=body.target,
                        method=tracking_method, focal_length=body.focal_length, solar_permit=body.solar_permit,
                        **body.guiding.model_dump()))
                except (ValueError, OSError) as exc:
                    details["lock_warning"] = str(exc)
            return {**result, **{key: value for key, value in details.items() if not key.startswith("_")}}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class SyncRequest(BaseModel):
    mode: Mode
    target: Body
    mount: motion.MountConfig
    solar_permit: str | None = None


@router.post("/sync")
async def sync_on_target(body: SyncRequest, digest=Depends(security.require_session)):
    """The user has centered the body by hand: teach the mount where it is."""
    require_solar_http(body.mode, body.solar_permit, digest)
    await stop_lock()
    found = {}

    async def target(mount):
        sky, _ = await asyncio.to_thread(topocentric, body.target, mount.location, Time.now())
        found["sky"] = sky
        return sky

    async def sync(mount, stop):
        believed = await mount.belief()
        found["error_arcmin"] = round(believed.separation(found["sky"]).arcmin, 1)
        found["method"] = await mount.sync(found["sky"])

    result = await acq.run_manual_motion(body.mount, target, center=sync, check_altitude=True)
    return {**result, "pointing_error_arcmin": found["error_arcmin"], "mount_sync": found["method"]}


@dataclass
class LockCalibration:
    """Image displacement in pixels per arcsec of east and north mount motion."""
    response: np.ndarray
    pier: int | None
    scale: float
    created: float
    mount_identity: str | None = None


CALIBRATIONS: dict[tuple[int, int], LockCalibration] = {}


class LockRequest(GuideTuning):
    server: int = Field(ge=1)
    camera: int = Field(ge=1)
    mount: motion.MountConfig
    mode: Mode
    target: Body
    method: Method
    focal_length: float = Field(gt=0, le=20000)
    solar_permit: str | None = None
    feature_x: float | None = Field(default=None, ge=0)
    feature_y: float | None = Field(default=None, ge=0)
    enabled: bool = True


class LiveGuideTuning(GuideTuning):
    solar_permit: str | None = None


@router.put("/lock/settings")
async def tune_target_lock(body: LiveGuideTuning,digest=Depends(security.require_session)):
    lock=run.lock
    if not lock or not lock.active:
        raise HTTPException(409,"Start target guiding first")
    require_solar_http(lock.request.mode,body.solar_permit,digest)
    for name,value in body.model_dump(exclude={"solar_permit"}).items():
        setattr(lock.request,name,value)
    return lock.status()


@dataclass
class TargetLock:
    request: LockRequest
    stop: asyncio.Event
    task: asyncio.Task | None = None
    state: str = "Starting"
    method: str = ""
    corrections: int = 0
    error_px: float | None = None
    active: bool = True
    anchor: tuple[float, float] | None = None
    point: tuple[float, float] | None = None
    radius: float | None = None
    guide_rates: dict | None = None

    def status(self):
        return {"state": self.state, "method": self.method, "corrections": self.corrections,
                "error_px": None if self.error_px is None else round(self.error_px, 2), "active": self.active,
                "point": self.point, "radius_px": self.radius, "guide_rates": self.guide_rates,
                "anchor": None if self.anchor is None else [round(value, 1) for value in self.anchor]}


LOCK_VIDEO_GRACE = 120


def start_target_lock(request):
    if run.lock and run.lock.active:
        raise ValueError("A target lock is already active")
    lock = TargetLock(request, asyncio.Event())
    run.lock = lock
    lock.task = asyncio.create_task(lock_loop(lock))
    return lock.status()


async def lock_loop(lock):
    from .acquisition import Cancelled
    request = lock.request
    endpoint = (request.server, request.camera)
    claimed = False
    try:
        async with acq.coordinator.controls:
            if acq.coordinator.mount_job:
                raise ValueError("Another operation is using the mount")
            await motion.require_idle_guider()
            acq.coordinator.mount_job = "video-lock"
            claimed = True
        url = acq.server_url(request.mount.server_id)
        config = request.mount.model_copy()
        config.identity = await motion.identity(url, "telescope", config.number)
        mount = motion.Mount(url, config)
        mount.system = await mount.read("equatorialsystem")
        if not await mount.read("tracking"):
            raise ValueError("Turn mount tracking on before locking on the target")
        pier = None
        with suppress(ValueError, indi.Unsupported):
            observed = await mount.read("sideofpier")
            pier = observed if observed in (0, 1) else None
        with suppress(ValueError, KeyError, indi.Unsupported):
            lock.guide_rates = (await mount.read("motioncontrols")).get("axis_guide_rates")
        tracker = PlanetaryTracker()
        mode = "planet" if request.mode == "planetary" else request.method
        if mode == "feature":
            mode = "surface"
        state = {"stamp": 0, "origin": None, "radius": None, "scale": None}

        def measure(image, origin):
            # Feature templates live in frame coordinates: follow window moves.
            if state["origin"] is not None and origin != state["origin"] and tracker.last is not None:
                tracker.last = (tracker.last[0]+state["origin"][0]-origin[0], tracker.last[1]+state["origin"][1]-origin[1])
            state["origin"] = origin
            if mode == "surface":
                if tracker.template is None:
                    if request.feature_x is not None and request.feature_y is not None:
                        x,y=request.feature_x-origin[0],request.feature_y-origin[1]
                    else:
                        x,y=contrast_point(image)
                    tracker.lock(image,x,y)
                return tracker.feature(image)
            return tracker.measure(image, mode, state["radius"])

        async def sample(timeout=4.):
            """('ok', sensor point) | ('lost', message) | ('video', None)."""
            deadline = time.monotonic()+timeout
            while not lock.stop.is_set():
                source, raw = run.source, run.raw
                if source is not None and run.endpoint == endpoint and raw and raw[1] > state["stamp"]:
                    frame, stamp = raw
                    state["stamp"] = stamp
                    if state["scale"] is None:
                        state["scale"] = 206.265*source.pitch/request.focal_length
                        location = mount.location
                        _, distance = await asyncio.to_thread(topocentric, request.target, location, Time.now())
                        state["radius"] = apparent_radius(request.target, distance, source.pitch, request.focal_length)
                    origin = (source.window.x, source.window.y)
                    image = await asyncio.to_thread(luminance, frame)
                    try:
                        x, y = await asyncio.to_thread(measure, image, origin)
                    except TargetLost as exc:
                        lock.point = None
                        return "lost", str(exc), image
                    lock.point = (float(x+origin[0]),float(y+origin[1]))
                    lock.radius = None if mode=="surface" else state["radius"]
                    return "ok", np.array(lock.point), image
                if time.monotonic() >= deadline:
                    return "video", None, None
                await asyncio.sleep(.04)
            raise Cancelled("Target lock released")

        async def steady(count=3):
            points = []
            for _ in range(count*3):
                kind, value, _ = await sample()
                if kind == "ok":
                    points.append(value)
                    if len(points) >= count:
                        return np.median(points, axis=0)
            raise TargetLost("The target could not be measured steadily for locking")

        # Choose what to follow. A disk that fills the sensor has no limb, so
        # lock on the highest-contrast surface detail near the center.
        lock.state = "Measuring target"
        while True:
            kind, value, image = await sample(LOCK_VIDEO_GRACE)
            if kind == "video":
                raise ValueError("No live video from the locked camera. Start a preview or recording first")
            if kind == "ok":
                break
            if mode == "planet" or mode == "surface":
                raise ValueError(f"Lock could not find {request.target.title()} in the live video: {value}")
            x, y = contrast_point(image)
            tracker.lock(image, x, y)
            mode = "surface"
        lock.method = {"planet": "planetary disk", "surface": "surface detail"}.get(mode, "disk limb")
        anchor = await steady()
        if mode in {"planet","disk","partial"} and run.crop:
            x,y,width,height = run.crop
            if mode=="planet" or 2*(state["radius"] or math.inf)<min(width,height):
                anchor = np.array([x+(width-1)/2,y+(height-1)/2])
        lock.anchor = tuple(map(float, anchor))
        scale = state["scale"]

        calibration = CALIBRATIONS.get(endpoint)
        if calibration is None or calibration.pier != pier or calibration.mount_identity != config.identity or time.monotonic()-calibration.created > 6*3600 \
                or abs(calibration.scale-scale) > .02*scale:
            lock.state = "Calibrating mount response"
            start = await steady()
            # Keep the followed detail inside a small ROI at any camera angle.
            window = run.source.window if run.source else None
            clearance = math.inf if window is None or mode != "surface" else min(
                start[0]-window.x, window.x+window.width-1-start[0],
                start[1]-window.y, window.y+window.height-1-start[1])-16
            probe = min(30., 40*scale, max(4*scale, clearance*scale/3))
            east = await SolarSystemAutoCenter.move_offset(mount, probe, 0, lock.stop, pier)
            after_east = await steady()
            north = await SolarSystemAutoCenter.move_offset(mount, 0, probe, lock.stop, pier)
            after_north = await steady()
            measured = np.column_stack((east, north))
            if abs(np.linalg.det(measured)) < probe**2*.12:
                raise ValueError("The mount did not move far enough to calibrate the target lock")
            response = np.column_stack((after_east-start, after_north-after_east)) @ np.linalg.inv(measured)
            singular = np.linalg.svd(response, compute_uv=False)*scale
            if not (.25 <= singular[-1] <= singular[0] <= 4 and singular[0]/singular[-1] < 4):
                raise ValueError("Lock calibration did not agree with the mount motion. Check the focal length")
            calibration = LockCalibration(response, pier, scale, time.monotonic(),config.identity)
            CALIBRATIONS[endpoint] = calibration
            # Undo the calibration moves before the drift integral starts learning.
            east, north = SolarSystemAutoCenter.correction(after_north-start, response, 3*probe)
            await SolarSystemAutoCenter.move_offset(mount, east, north, lock.stop, pier)
            state["stamp"] = time.time_ns()

        width = min(run.source.width, run.source.height) if run.source else 1000
        maximum = min(20., .2*width*scale)
        lock.state = f"Locked on {lock.method}"
        logging.getLogger("uvicorn.error").info("%s lock engaged using %s at %.1f, %.1f px",
                                                request.target, lock.method, *anchor)
        missing_since = lost_since = None
        # Proportional correction plus an integral term that learns a steady
        # drift (imperfect lunar/solar rate, polar alignment) and cancels it.
        integral = np.zeros(2)
        while not lock.stop.is_set():
            if run.focus_task and not run.focus_task.done():
                lock.state = "Holding corrections during autofocus"
                await asyncio.sleep(.2)
                continue
            points = []
            window_end = time.monotonic()+request.averaging_seconds
            kind = message = None
            # Average more frames only while the target sits still. Under drift
            # a quick correction matters more than resisting seeing.
            samples_per_second = 5 if np.linalg.norm(integral)<request.deadband/2 else 2
            wanted = min(60,max(2,round(samples_per_second*request.averaging_seconds)))
            while time.monotonic() < window_end and len(points) < wanted:
                kind, message, _ = await sample(2.)
                if kind == "ok":
                    points.append(message)
                elif kind == "video":
                    break
            if not points:
                now = time.monotonic()
                if kind == "video":
                    missing_since = missing_since or now
                    lock.state = "Waiting for video (lock held)"
                    if now-missing_since > LOCK_VIDEO_GRACE:
                        raise ValueError("Lock released: no live video for two minutes")
                else:
                    lost_since = lost_since or now
                    lock.state = f"Target lost, holding: {message}"
                await asyncio.sleep(.3)
                continue
            missing_since = lost_since = None
            if pier is not None:
                observed = -1
                with suppress(ValueError, indi.Unsupported):
                    observed = await mount.read("sideofpier")
                if observed not in (pier, -1):
                    raise ValueError("Lock released: the mount changed pier side")
            error = np.median(points, axis=0)-anchor
            lock.error_px = float(np.linalg.norm(error))
            integral = integral+.3*error
            limit = 4*request.deadband+10
            if np.linalg.norm(integral) > limit:
                integral *= limit/np.linalg.norm(integral)
            command = request.correction_fraction*error+integral
            if lock.error_px <= request.deadband and np.linalg.norm(command) < max(.5, request.deadband/2):
                lock.state = f"Locked on {lock.method} · {lock.error_px:.1f} px"
                continue
            if lock.error_px <= request.deadband:
                command = integral
            east, north = SolarSystemAutoCenter.correction(command, calibration.response, maximum)
            await SolarSystemAutoCenter.move_offset(mount, east, north, lock.stop, pier)
            lock.corrections += 1
            lock.state = f"Locked on {lock.method} · corrected {lock.error_px:.1f} px"
            state["stamp"] = time.time_ns()
        lock.state = "Released"
    except Cancelled:
        lock.state = "Released"
    except (ValueError, TargetLost, indi.Unsupported, KeyError) as exc:
        logging.getLogger("uvicorn.error").warning("Target lock stopped: %s", exc)
        lock.state = f"Stopped: {exc}"
    except Exception as exc:
        logging.getLogger("uvicorn.error").exception("Target lock failed")
        lock.state = f"Stopped: {exc}"
    finally:
        lock.active = False
        if claimed and acq.coordinator.mount_job == "video-lock":
            acq.coordinator.mount_job = None


@router.post("/lock")
async def target_lock(body: LockRequest, digest=Depends(security.require_session)):
    if not body.enabled:
        await stop_lock()
        return run.lock.status() if run.lock else None
    require_solar_http(body.mode, body.solar_permit, digest)
    if run.settings is None or (body.mode,body.target)!=(run.settings.mode,run.settings.target):
        raise HTTPException(409,"Start live video in the selected target mode before guiding")
    try:
        if run.endpoint != (body.server, body.camera) or run.source is None:
            raise ValueError("Start a video preview or recording on this camera first")
        await stop_lock()
        return start_target_lock(body)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
