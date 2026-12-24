"""Server-owned INDI guiding session with calibrated, bounded corrections."""
import asyncio
import hashlib
import io
import uuid
from dataclasses import dataclass
import json
import logging
import time
from collections import deque
from contextlib import suppress
from datetime import datetime, timezone

import numpy as np
from astropy.io import fits
import astropy.units as u
from astropy.coordinates import AltAz, SkyCoord, TETE, get_sun
from astropy.time import Time
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from typing import Literal

from . import automation, diagnostic_trace
from . import acquisition, local_indi
from .database import connection, database_path
from .guide_measurements import (AxisCorrection, CALIBRATION_MAX_STEPS, GuideStarSet, calibration_matrix,
                                 calibration_reference, guide_stars, phd2_calibration_step, select_primary)
from .images import jpeg_preview, write_fits_atomic
from .security import require_session

router = APIRouter(prefix="/api/guiding", dependencies=[Depends(require_session)])
PULSE = (("TELESCOPE_TIMED_GUIDE_WE", "TIMED_GUIDE_W", "TIMED_GUIDE_E"),
         ("TELESCOPE_TIMED_GUIDE_NS", "TIMED_GUIDE_N", "TIMED_GUIDE_S"))


class GuideProfile(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    camera: int = Field(ge=1)
    mount: int = Field(ge=1)
    focal_length: float = Field(gt=0, le=20000)
    exposure: float = Field(default=1.5, ge=.05, le=20)
    gain: int | None = Field(default=None, ge=0)
    offset: int | None = Field(default=None, ge=0)
    binning: int = Field(default=1, ge=1, le=8)
    roi_x: int = Field(default=0, ge=0)
    roi_y: int = Field(default=0, ge=0)
    roi_width: int | None = Field(default=None, ge=32)
    roi_height: int | None = Field(default=None, ge=32)
    frame_delay: float = Field(default=.1, ge=0, le=15)
    timeout: float = Field(default=20, ge=3, le=90)
    multi_star: bool = True
    auto_exposure: bool = False
    min_exposure: float = Field(default=.2, ge=.05, le=20)
    max_exposure: float = Field(default=5, ge=.05, le=20)
    snr_target: float = Field(default=25, ge=8, le=100)
    # PHD2 "search region" in guide pixels.
    search_radius: float = Field(default=15, ge=5, le=75)
    # Calibration pulses are computed like PHD2 from focal length, pixel size,
    # binning, guide rate and declination. These legacy fields are ignored.
    calibration_ms: int = Field(default=600, ge=50, le=2000)
    calibration_dec_ms: int | None = Field(default=None, ge=50, le=2000)
    calibration_steps: int = Field(default=12, ge=4, le=24)
    calibration_distance: int = Field(default=25, ge=10, le=100)
    assume_dec_orthogonal: bool = False
    measure_backlash: bool = False
    dec_backlash_ms: int = Field(default=0, ge=0, le=2000)
    ra_algorithm: Literal["hysteresis","predictive","lowpass","resist","proportional"] = "hysteresis"
    dec_algorithm: Literal["hysteresis","lowpass","resist","proportional"] = "resist"
    dec_mode: Literal["auto","north","south","off"] = "auto"
    # PHD2 defaults: Hysteresis 10 %, RA aggression 70 %, ResistSwitch 100 %.
    aggressiveness_ra: float = Field(default=.7, ge=.1, le=1)
    aggressiveness_dec: float = Field(default=1., ge=.1, le=1)
    ra_hysteresis: float = Field(default=.1, ge=0, le=.5)
    resist_fast_switch: bool = True
    min_move: float = Field(default=.2, ge=0, le=5)
    max_pulse: int = Field(default=2500, ge=25, le=5000)
    period: float = Field(default=480, ge=30, le=1800)
    restore_calibration: bool = True
    use_darks: bool = True
    max_ra_ms: int | None = Field(default=None, ge=25, le=5000)
    max_dec_ms: int | None = Field(default=None, ge=25, le=5000)
    # PHD2 "Reverse Dec output after meridian flip". Always on for OnStep.
    reverse_dec_after_flip: bool = True
    dither_enabled: bool | None = None
    dither_pixels: Literal[1,2,3,5,10] = 3
    dither_every: int = Field(default=1,ge=1,le=1000)
    dither_ra_only: bool = False
    dither_stability: Literal[.6,1,2,3,4] = 2
    dither_settle: Literal[1,3,5,10,15] = 5
    dither_timeout_action: Literal["continue", "halt"] = "continue"
    dither_timeout: int = Field(default=60, ge=30, le=600)
    settle_arcsec: float | None = Field(default=2, gt=0, le=30)
    settle_pixels: float = Field(default=1.5, gt=0, le=10)
    settle_seconds: float = Field(default=6, ge=1, le=30)
    settle_timeout: float = Field(default=60, ge=10, le=180)


class GuideAction(BaseModel):
    profile: int | None = Field(default=None, ge=1)
    distance: float = Field(default=2, gt=0, le=15)
    ra_only: bool = False
    confirm_slew: bool = False
    use_current_pier: bool = False
    rig_profile: int | None = Field(default=None, ge=1)
    capped: bool = False
    dark_count: int = Field(default=5, ge=3, le=15)
    direction: Literal["north","south","east","west"] | None = None
    pulse_ms: int = Field(default=200, ge=25, le=1000)
    assistant_seconds: int = Field(default=120, ge=20, le=3600)
    x: float | None = Field(default=None, ge=0)
    y: float | None = Field(default=None, ge=0)


def profile_for(camera, mount, selected=None):
    from .dslr import device_is_dslr
    if device_is_dslr(camera):
        raise ValueError("DSLR and mirrorless cameras cannot be used as guide cameras")
    with connection() as db:
        row = db.execute("SELECT id,settings FROM guide_profiles WHERE camera=? AND mount=? AND (? IS NULL OR id=?) ORDER BY modified DESC LIMIT 1",
                         (camera,mount,selected,selected)).fetchone()
    if not row:
        raise ValueError("Save a guiding profile for this guide camera and mount in the Guiding workspace")
    return row[0],GuideProfile.model_validate_json(row[1])


class CalibrationPoint(BaseModel):
    seconds: float = Field(ge=0, le=60, allow_inf_nan=False)
    x: float = Field(allow_inf_nan=False)
    y: float = Field(allow_inf_nan=False)


class ManualCalibration(BaseModel):
    profile: int = Field(ge=1)
    ra: list[CalibrationPoint] = Field(min_length=3, max_length=24)
    dec: list[CalibrationPoint] = Field(min_length=3, max_length=24)


def dark_key(compatibility, seconds):
    raw = json.dumps({**compatibility,"EXPTIME":round(seconds,3)},sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()


def dark_directory():
    return database_path().parent/"guide-darks"


def load_dark(compatibility, seconds):
    key = dark_key(compatibility,seconds)
    with connection() as db:
        row = db.execute("SELECT filename FROM guide_darks WHERE match_key=?",(key,)).fetchone()
    if not row:
        return None
    dark = fits.getdata(dark_directory()/row[0],memmap=False).astype(np.float32)
    median = float(np.median(dark))
    noise = max(1.,float(np.median(np.abs(dark-median)))*1.4826)
    return dark,np.abs(dark-median)>8*noise


def subtract_dark(pixels, correction):
    from scipy.ndimage import median_filter
    dark,bad = correction
    if pixels.shape != dark.shape:
        return pixels
    corrected = np.maximum(pixels.astype(np.float32)-dark,0)
    if np.any(bad):
        corrected[bad] = median_filter(corrected,size=3)[bad]
    return corrected


class GuideExposureTimeout(ValueError):
    pass


class Guider:
    def __init__(self):
        self.task = None
        self.stop = asyncio.Event()
        self.profile = None
        self.ident = None
        self.mode = "Idle"
        self.error = ""
        self.frame = None
        self.jpeg = None
        self.stars = []
        self.star_set = None
        self.lost_frames = 0
        self.session_pier = None
        self.pier_checked = 0.
        self.selection = None
        self.matrix = None
        self.history = deque(maxlen=240)
        self.target = np.zeros(2)
        self.comet_drift = None
        self.last = np.zeros(2)
        self.scale = None
        self.dithering = False
        self.last_match = 0.
        self.settled_since = None
        self.frame_stamp = 0.
        self.context = None
        self.calibration_trace = []
        self.measured_backlash = None
        self.session_id = None
        self.axes = [AxisCorrection(),AxisCorrection()]
        self.dec_sign = 0
        self.calibration_status = None
        self.fresh_calibration = None
        self.dark_filename = None
        self.dark_count = 5
        self.assistant_seconds = 120
        self.no_stars_since = None
        self.tracking_only = False
        self.cloud_homing = False
        self.calibration_verified = False
        self.last_correction_error = None
        self.divergent_corrections = 0

    @property
    def reference(self):
        return self.star_set.stars if self.star_set else []

    @property
    def alive(self):
        return self.task is not None and not self.task.done()

    @property
    def camera(self):
        return self.profile.camera if self.alive and self.profile else None

    @property
    def moves_mount(self):
        return self.alive and self.mode not in ("Looping","Assistant","Dark collection")

    def mount_path(self, member):
        return f"/devices/telescope/{self.profile.mount}/{member}"

    async def mount_read(self, member, optional=False):
        try:
            return await local_indi.get(local_indi.URL,self.mount_path(member))
        except local_indi.Unsupported:
            if not optional:
                raise

    async def configure(self, ident, profile, action, dark_count=5, assistant_seconds=120):
        from .dslr import device_is_dslr
        if device_is_dslr(profile.camera):
            raise ValueError("DSLR and mirrorless cameras cannot be used as guide cameras")
        if self.alive:
            raise ValueError("Stop the current guiding operation first")
        coordinator = acquisition.coordinator
        if any(endpoint == (local_indi.URL, profile.camera) for _,endpoint,_,_ in coordinator.active.values()):
            raise ValueError("The assigned guide camera is busy acquiring images")
        profile = profile.model_copy(update={"roi_x":0,"roi_y":0,"roi_width":None,"roi_height":None,"frame_delay":.1})
        same_profile = self.ident == ident
        if not same_profile or self.cloud_homing or time.time()-self.frame_stamp > 300:
            self.no_stars_since = None
            self.tracking_only = False
        self.cloud_homing = False
        with connection() as db:
            stored=db.execute("SELECT settings FROM guide_profiles WHERE id=?",(ident,)).fetchone()
        if stored:
            flags=json.loads(stored[0])
            profile=profile.model_copy(update={"reverse_dec_after_flip":flags.get("reverse_dec_after_flip",flags.get("auto_flip_dec",profile.reverse_dec_after_flip))})
        self.ident, self.profile = ident, profile
        if profile.settle_timeout<=profile.settle_seconds or profile.min_exposure>profile.max_exposure:
            raise ValueError("Check settling and automatic exposure limits")
        guide = acquisition.Camera(local_indi.URL,profile.camera)
        if not await guide.read("connected"):
            raise ValueError("Connect the guide camera")
        deadline = time.monotonic() + 8
        while await guide.read("camerastate") == 2 and time.monotonic() < deadline:
            await asyncio.sleep(.1)
        if await guide.read("camerastate") != 0:
            raise ValueError("The guide camera did not return to idle after the previous exposure")
        if action not in ("Looping","Dark collection"):
            await self.check_mount()
        self.context = await self.calibration_context() if action not in ("Looping","Dark collection") else None
        self.matrix = self.saved_matrix() if self.context else None
        if action in ("Guiding","Assistant") and self.matrix is None:
            raise ValueError("No usable saved calibration for this guiding profile. Calibrate explicitly in Guiding.")
        self.scale = float(await guide.read("pixelsizex"))*profile.binning*206.265/profile.focal_length
        if action == "Calibrating":
            self.calibration_status = await profile_calibration_step(profile, scale=self.scale)
            self.profile = profile = profile.model_copy(update={
                "calibration_ms": self.calibration_status["ra_ms"],
                "calibration_dec_ms": self.calibration_status["dec_ms"],
            })
        if action != "Calibrating":
            self.calibration_status = None
        self.history.clear()
        self.calibration_verified = False
        self.last_correction_error = None
        self.divergent_corrections = 0
        self.star_set = None
        self.lost_frames = 0
        self.session_pier = self.context.get("pier") if self.context else None
        self.pier_checked = time.monotonic()
        self.target = np.zeros(2)
        self.comet_drift = None
        self.last = np.zeros(2)
        self.axes = [AxisCorrection(),AxisCorrection()]
        self.dec_sign = 0
        self.dithering = False
        self.last_match = 0.
        self.settled_since = None
        self.error = ""
        self.mode = action
        self.dark_count = dark_count
        self.assistant_seconds = assistant_seconds
        self.stop = asyncio.Event()
        self.session_id = None
        if action in ("Guiding","Assistant","Calibrating"):
            with connection() as db:
                self.session_id = db.execute("INSERT INTO guide_sessions(profile_id,mode,started,image_scale) VALUES(?,?,?,?)",
                                             (ident,action,time.time(),self.scale)).lastrowid
        self.task = asyncio.create_task(self.run(guide,action))

    async def check_mount(self):
        if not await self.mount_read("connected") or await self.mount_read("slewing") or not await self.mount_read("tracking"):
            raise ValueError("Guiding requires a connected, tracking mount that is idle")
        if await self.mount_read("atpark",optional=True):
            raise ValueError("The mount is parked")
        _, device, _, _ = local_indi.selected(local_indi.URL,self.mount_path("connected"))
        if not all({positive,negative} <= local_indi.writable_vector(device,field).keys()
                   for field,positive,negative in PULSE):
            raise ValueError("The mount driver does not expose writable INDI timed guide pulses")

    async def calibration_context(self):
        settings = self.profile
        camera = await acquisition.camera_identity(local_indi.URL,settings.camera)
        mount = await acquisition.motion.identity(local_indi.URL,"telescope",settings.mount)
        pier = await self.mount_read("sideofpier",optional=True)
        controls = await self.mount_read("motioncontrols")
        return {"camera":camera,"mount":mount,"binning":settings.binning,"focal_length":settings.focal_length,
                "pier":pier,"rate":controls.get("guide_rate"),
                "declination":await self.mount_read("declination",optional=True)}

    def saved_matrix(self):
        with connection() as db:
            row = db.execute("SELECT context,matrix FROM guide_calibrations WHERE profile_id=?",
                             (self.ident,)).fetchone()
        if row is None:
            return None
        previous = json.loads(row[0])
        current = self.context
        if any(previous.get(key) != current.get(key) for key in ("camera", "mount")):
            return None
        matrix = np.array(json.loads(row[1]), dtype=float)
        if matrix.shape != (2, 2) or not np.isfinite(matrix).all() or abs(np.linalg.det(matrix)) < 1e-9:
            return None
        # Convert the saved pixel displacement per second of guiding pulse
        # to the current optical scale and reported guide rate.
        old_scale = previous.get("focal_length", 0) / previous.get("binning", 1)
        new_scale = current.get("focal_length", 0) / current.get("binning", 1)
        if old_scale > 0 and new_scale > 0:
            matrix *= new_scale / old_scale
        old_rate, new_rate = previous.get("rate"), current.get("rate")
        if old_rate and new_rate:
            matrix *= new_rate / old_rate
        past_dec, now_dec = previous.get("declination"), current.get("declination")
        if past_dec is not None and now_dec is not None:
            original, updated = np.cos(np.deg2rad([past_dec, now_dec]))
            if original < .02 or updated < .02:
                return None
            matrix[:, 0] *= updated / original
        old_pier, new_pier = previous.get("pier"), current.get("pier")
        if old_pier in (0, 1) and new_pier in (0, 1) and old_pier != new_pier:
            matrix = self.flip(matrix)
        return matrix

    def mount_is_onstep(self):
        with suppress(Exception):
            _, device, _, _ = local_indi.selected(local_indi.URL, self.mount_path("connected"))
            return device.devicename == "LX200 OnStep"
        return False

    def dec_flip_required(self):
        """PHD2 'Reverse Dec output after meridian flip'. OnStep needs it."""
        return bool(self.profile is None or self.profile.reverse_dec_after_flip) or self.mount_is_onstep()

    def flip(self, matrix):
        """PHD2 FlipCalibration: the RA direction always reverses with the
        camera after a German-equatorial flip; Dec reverses only when the
        mount needs Dec output reversed after the flip."""
        matrix = np.array(matrix, dtype=float)
        matrix[:, 0] *= -1
        if self.dec_flip_required():
            matrix[:, 1] *= -1
        return matrix

    async def check_pier_side(self, now):
        """Flip the calibration live if the mount changed pier while guiding."""
        if self.matrix is None or now-self.pier_checked < 10:
            return
        self.pier_checked = now
        with suppress(ValueError, local_indi.Unsupported):
            pier = await self.mount_read("sideofpier", optional=True)
            if self.session_pier in (0, 1) and pier in (0, 1) and pier != self.session_pier:
                self.matrix = self.flip(self.matrix)
                self.session_pier = pier
                self.star_set = None
                self.calibration_verified = False
                self.log_event("meridian_flip", "Pier side changed. Calibration flipped (RA reversed"
                               + (", Dec reversed" if self.dec_flip_required() else ", Dec unchanged") + ").")
            elif pier in (0, 1):
                self.session_pier = pier


    async def pulse(self, axis, seconds):
        if self.stop.is_set() or self.mode in ("Looping","Paused","Assistant") or abs(seconds)<.001:
            return 0
        await self.check_mount()
        return await local_indi.guide_pulse(
            local_indi.URL, self.mount_path("connected"), PULSE[axis], seconds)

    async def verify_calibration(self, measure, initial):
        """Confirm the saved signed camera directions before sending correction feedback."""
        reference = self.star_set
        position = initial.copy()

        async def locate():
            nonlocal position
            for _ in range(3):
                acquisition.motion.ensure_not_cancelled(self.stop)
                shift, _ = reference.update(await measure(),position,self.profile.search_radius)
                if shift is not None:
                    position = shift
                    return shift.copy()
            raise ValueError("Guide stars were lost while checking calibration response")

        for axis, name in enumerate(("RA","Dec")):
            if axis==1 and self.profile.dec_mode=="off":
                continue
            expected = self.matrix[:,axis]
            rate = float(np.linalg.norm(expected))
            duration = min(1.5,max(.25,4/rate), (getattr(self.profile,"max_ra_ms" if axis==0 else "max_dec_ms") or self.profile.max_pulse)/1000)
            sign = -1 if axis==1 and self.profile.dec_mode=="south" else 1
            start = position.copy()
            sent = abs(await self.pulse(axis,sign*duration))/1000
            if sent<=0:
                raise ValueError(f"{name} calibration check pulse was not confirmed")
            try:
                end = await locate()
            finally:
                if not self.stop.is_set():
                    await self.pulse(axis,-sign*sent)
            returned = await locate()
            outward, inward = (end-start)*sign, (end-returned)*sign
            response = (outward+inward)/2
            if axis==1 and np.linalg.norm(inward)<.45*np.linalg.norm(outward):
                response = outward  # Reversal can be taken up by Dec backlash.
            length = float(np.linalg.norm(response))
            agreement = float(response@expected)/(max(length,1e-9)*rate)
            self.log_event("calibration_check", f"{name}: expected {rate*sent:.2f} px; measured {length:.2f} px; direction agreement {agreement:.2f}",quiet=True)
            if length < max(.45,rate*sent*.20) or agreement < .70 or length > 3*rate*sent+1:
                raise ValueError(f"Saved guiding calibration does not match {name} response. Recalibrate with the guide camera in its current orientation.")
        self.calibration_verified = True
        self.log_event("calibration_verified","Saved guiding calibration verified on the current field.",quiet=True)
        return position

    async def expose(self, camera, seconds, width, height, maximum, *, dark=False):
        if await camera.read("camerastate") != 0:
            raise ValueError("Guide camera is busy")
        await camera.write("startexposure",Duration=seconds,Light=not dark,FrameType="Dark" if dark else "Light")
        try:
            deadline = time.monotonic()+seconds+self.profile.timeout
            while not await camera.read("imageready"):
                if await camera.read("camerastate")==5:
                    raise ValueError("The guide camera reported an exposure error")
                if time.monotonic()>deadline:
                    raise GuideExposureTimeout("The guide exposure did not finish")
                await asyncio.sleep(.075)
            return await local_indi.camera_image(camera.url,camera.base+"imagearray",width,height,maximum)
        except BaseException:
            with suppress(ValueError, OSError):
                if await camera.read("camerastate") == 2 and await camera.read("canabortexposure",optional=True):
                    await camera.write("abortexposure")
                deadline = time.monotonic() + min(30, seconds + 5)
                while await camera.read("camerastate") == 2 and time.monotonic() < deadline:
                    await asyncio.sleep(.1)
            raise

    def missing_stars(self, now, *, timeout=False):
        if self.no_stars_since is None:
            self.no_stars_since = now
            self.tracking_only = True
            detail = "Guide exposure timed out" if timeout else "No visible guide stars"
            self.log_event("star_loss", detail + ". Continuing with mount tracking only.")
        self.settled_since = None
        self.dithering = False
        if now - self.no_stars_since < 30 * 60:
            return False
        self.error = "No usable guide stars for 30 minutes. Stopping acquisition and returning the mount to Home or Park."
        self.log_event("cloud_timeout", self.error)
        self.cloud_homing = True
        acquisition.coordinator.request_cloud_home(self.profile.mount, self.session_id, self.error)
        return True

    async def run(self, camera, action):
        settings = self.profile
        try:
            for name,value in (("gain",settings.gain),("offset",settings.offset)):
                if value is not None:
                    await camera.write(name,**{name.capitalize():value})
            for axis in ("x","y"):
                if settings.binning > await camera.read("maxbin"+axis):
                    raise ValueError("Guide camera does not support the selected binning")
                await camera.write("bin"+axis,**{"Bin"+axis.upper():settings.binning})
                await camera.write("start"+axis,**{"Start"+axis.upper():0})
                size = await camera.read("camerasize"+axis)
                await camera.write("num"+axis,**{"Num"+axis.upper():size//settings.binning})
            width,height = await camera.read("numx"),await camera.read("numy")
            if settings.roi_width is not None or settings.roi_height is not None:
                if settings.roi_width is None or settings.roi_height is None:
                    raise ValueError("Enter both guide ROI dimensions")
                roi = {"X":settings.roi_x,"Y":settings.roi_y,"WIDTH":settings.roi_width,"HEIGHT":settings.roi_height}
                if (any(value%settings.binning for value in roi.values())
                    or settings.roi_x+settings.roi_width>width*settings.binning
                    or settings.roi_y+settings.roi_height>height*settings.binning):
                    raise ValueError("The guide ROI must fit the sensor and align with the binning")
                backend,device,_,_ = local_indi.selected(local_indi.URL,camera.base+"numx")
                await local_indi.send(backend,device,"CCD_FRAME",roi)
                width,height = await camera.read("numx"),await camera.read("numy")
                if width!=settings.roi_width//settings.binning or height!=settings.roi_height//settings.binning:
                    raise ValueError("The guide camera did not confirm the requested ROI size")
            maximum = await camera.read("maxadu")
            if width*height>20_000_000:
                raise ValueError("Bin the guide camera to a resolution under 20 megapixels")
            compatibility = None
            if action=="Dark collection" or (settings.use_darks and dark_directory().exists()):
                identity = await acquisition.camera_identity(local_indi.URL,settings.camera)
                compatibility = {"CAMUID":identity,"XBINNING":settings.binning,"ROIX":settings.roi_x if settings.roi_width else 0,
                                 "ROIY":settings.roi_y if settings.roi_height else 0,"ROIW":width,"ROIH":height}
                for key,member in (("GAIN","gain"),("OFFSET","offset"),("CCD-TEMP","ccdtemperature"),("READMODE","readoutmode")):
                    value = await camera.read(member,optional=True)
                    if value is not None:
                        compatibility[key] = round(value/2)*2 if key=="CCD-TEMP" else value
            if action=="Dark collection":
                if width*height*self.dark_count>42_000_000:
                    raise ValueError("Limit dark collection to 42 million total pixels. Increase binning or reduce frame count.")
                frames = []
                for _ in range(self.dark_count):
                    if self.stop.is_set():
                        return
                    frames.append(await self.expose(camera,settings.exposure,width,height,maximum,dark=True))
                master = await asyncio.to_thread(lambda:np.median(frames,axis=0).astype(frames[0].dtype))
                filename = uuid.uuid4().hex+".fits"
                path = dark_directory()/filename
                await asyncio.to_thread(write_fits_atomic,path,master,{**compatibility,"EXPTIME":settings.exposure,"IMAGETYP":"Dark"})
                key = dark_key(compatibility,settings.exposure)
                with connection() as db:
                    previous = db.execute("SELECT filename FROM guide_darks WHERE match_key=?",(key,)).fetchone()
                    db.execute("INSERT OR REPLACE INTO guide_darks VALUES(?,?,?,?)",(key,self.ident,filename,time.time()))
                if previous:
                    (dark_directory()/previous[0]).unlink(missing_ok=True)
                self.dark_filename = filename
                return
            corrected_for = None
            correction = None
            current_exposure = settings.exposure

            async def measure():
                nonlocal current_exposure,corrected_for,correction
                self.frame = await self.expose(camera,current_exposure,width,height,maximum)
                if compatibility and corrected_for!=round(current_exposure,3):
                    corrected_for = round(current_exposure,3)
                    correction = await asyncio.to_thread(load_dark,compatibility,current_exposure)
                measured = self.frame
                if correction is not None:
                    measured = await asyncio.to_thread(subtract_dark,self.frame,correction)
                aperture=max(6,min(24,int(np.ceil(5.5/max(self.scale or 1,.05)))))
                self.stars = await asyncio.to_thread(guide_stars,measured,maximum,aperture=aperture,
                                                     hfd_max=max(10,min(35,5/max(self.scale or 1,.05))))
                self.jpeg = await asyncio.to_thread(jpeg_preview,self.frame,max_width=1280,max_height=960,max_adu=maximum)
                self.frame_stamp = time.time()
                if settings.auto_exposure or (action=="Calibrating" and not self.stars):
                    snr = self.stars[0]["snr"] if self.stars else 2
                    current_exposure = float(np.clip(current_exposure*np.clip((settings.snr_target/snr)**.7,.65,1.6),
                                                      settings.min_exposure,settings.max_exposure))
                return self.stars

            if action=="Calibrating":
                await self.calibrate(measure)
                return
            started = time.monotonic()
            while not self.stop.is_set():
                if action=="Assistant" and time.monotonic()-started>=self.assistant_seconds:
                    return
                try:
                    stars = await measure()
                except GuideExposureTimeout:
                    if self.mode != "Guiding" or self.stop.is_set():
                        raise
                    self.log_event("guide_timeout", "Guide exposure timed out. Waiting for the camera to become idle before retrying.")
                    if self.missing_stars(time.monotonic(), timeout=True):
                        return
                    while not self.stop.is_set() and await camera.read("camerastate") == 2:
                        if self.missing_stars(time.monotonic(), timeout=True):
                            return
                        await asyncio.sleep(.5)
                    continue
                if self.mode=="Looping":
                    await asyncio.sleep(settings.frame_delay)
                    continue
                now = time.monotonic()
                if self.mode == "Guiding" and (not stars or self.no_stars_since is not None):
                    if self.missing_stars(now):
                        return
                    if not stars:
                        self.log_event("drop", "No usable guide stars", quiet=True)
                if not stars:
                    await asyncio.sleep(settings.frame_delay)
                    continue
                if self.mode in ("Guiding","Paused"):
                    await self.check_pier_side(now)
                if self.tracking_only:
                    self.log_event("reacquired", "Guide stars visible again. Guiding resumed with a new star lock.")
                    self.no_stars_since = None
                    self.tracking_only = False
                    self.reset_reference(stars, now)
                if self.star_set is None:
                    self.reset_reference(stars, now)
                shift, event = self.star_set.update(stars, self.last, settings.search_radius)
                if event:
                    self.log_event("star_switch", event)
                if shift is None:
                    # PHD2 "star lost": no correction this frame. Keep trying the
                    # same stars, widen the search, and only then relock on new
                    # stars without moving the lock position.
                    self.lost_frames += 1
                    self.settled_since = None
                    self.log_event("drop", "Guide star lost", quiet=True)
                    if self.lost_frames >= 3:
                        shift, _ = self.star_set.update(stars, self.last, 3*settings.search_radius)
                    if shift is None:
                        if self.lost_frames >= 6:
                            self.log_event("relock", "All locked guide stars lost. Locked new stars at the same lock position.")
                            self.reset_reference(stars, now, keep_lock=True)
                            self.lost_frames = 0
                        await asyncio.sleep(settings.frame_delay)
                        continue
                self.lost_frames = 0
                if self.mode=="Guiding" and not self.calibration_verified:
                    shift = await self.verify_calibration(measure,shift)
                    now = time.monotonic()
                self.last = shift
                self.last_match = now
                delta = shift-self.target-self.comet_offset(now)
                if self.mode in ("Paused","Assistant"):
                    axes = (np.linalg.solve(self.matrix,delta)*np.linalg.norm(self.matrix,axis=0)
                            if self.matrix is not None else delta)
                    self.record({"utc":time.time(),"ra":float(axes[0]*self.scale),"dec":float(axes[1]*self.scale),
                                         "snr":self.star_set.primary["snr"],"ra_ms":0,"dec_ms":0})
                elif self.matrix is not None:
                    await self.correct(delta,now,self.star_set.primary["snr"])
                await asyncio.sleep(settings.frame_delay)
        except Exception as exc:
            if not self.stop.is_set():
                diagnostic_trace.record("guiding", "failure", error=type(exc).__name__)
                self.error = str(exc)
        finally:
            self.mode = "Error" if self.error else "Idle"
            if self.session_id is not None:
                with connection() as db:
                    db.execute("UPDATE guide_sessions SET ended=?,detail=? WHERE id=?",(time.time(),self.error,self.session_id))

    def record(self, row):
        self.history.append(row)
        if self.session_id is not None:
            with connection() as db:
                db.execute("INSERT INTO guide_samples(session_id,utc,payload) VALUES(?,?,?)",
                           (self.session_id,row["utc"],json.dumps(row)))

    def log_event(self, event, detail, quiet=False):
        if not quiet:
            logging.getLogger(__name__).warning("%s", detail)
            diagnostic_trace.record("guiding", event, detail=detail)
            if event in {"star_loss", "cloud_timeout", "runaway_corrections"}:
                automation.notify("Guiding problem", detail, key=f"guiding-{event}")
        if self.session_id is not None:
            with connection() as db:
                db.execute("INSERT INTO guide_events(session_id,utc,event,detail) VALUES(?,?,?,?)",
                           (self.session_id,time.time(),event,detail))

    def reset_reference(self, stars, now, keep_lock=False):
        """Lock a primary star and keep the others ready as backups.

        With ``keep_lock`` the new stars inherit the current displacement so
        the lock position (and any dither offset) does not jump."""
        height, width = self.frame.shape[:2] if self.frame is not None else (0, 0)
        try:
            primary = select_primary(stars, width, height, self.profile.search_radius, self.selection)
        except ValueError:
            self.selection = None
            primary = select_primary(stars, width, height, self.profile.search_radius)
        offset = self.last if keep_lock else np.zeros(2)
        shifted = [{**star, "x": star["x"]-float(offset[0]), "y": star["y"]-float(offset[1])} for star in stars]
        self.star_set = GuideStarSet(shifted, shifted[stars.index(primary)], search_radius=self.profile.search_radius)
        if not self.profile.multi_star:
            self.star_set.MAXIMUM = 1
            self.star_set.stars = self.star_set.stars[:1]
        if keep_lock:
            return
        self.last = np.zeros(2)
        self.target = np.zeros(2)
        self.axes = [AxisCorrection(), AxisCorrection()]
        self.dec_sign = 0
        self.settled_since = None
        self.last_correction_error = None
        self.divergent_corrections = 0
        self.dithering = False
        if self.comet_drift is not None:
            self.comet_drift = (now, np.zeros(2), self.comet_drift[2])

    def set_comet_drift(self, east, north):
        """Move the guide-star lock with the expected drift during comet tracking."""
        now = time.monotonic()
        offset = self.comet_offset(now)
        axes = self.matrix / np.linalg.norm(self.matrix, axis=0)
        # The calibration's positive directions are West and North.
        speed = axes @ np.array([-east, north]) / (3600 * self.scale)
        self.comet_drift = (now, offset, speed)

    def comet_offset(self, now):
        if self.comet_drift is None:
            return np.zeros(2)
        start, offset, speed = self.comet_drift
        return offset + max(0, now-start)*speed

    async def correct(self, delta, now, snr):
        profile = self.profile
        error_seconds = np.linalg.solve(self.matrix,delta)
        rates = np.linalg.norm(self.matrix,axis=0)
        error_px = error_seconds*rates
        threshold = (profile.dither_stability/self.scale if self.dithering else
                     profile.settle_arcsec/self.scale if profile.settle_arcsec is not None else profile.settle_pixels)
        error = float(np.linalg.norm(error_px))
        within = error<=threshold
        if self.last_correction_error is not None and error>max(2.,threshold*2):
            if error > self.last_correction_error + .25:
                self.divergent_corrections += 1
            else:
                self.divergent_corrections = max(0,self.divergent_corrections-1)
        else:
            self.divergent_corrections = 0
        if self.divergent_corrections>=3:
            detail = f"Guide corrections increased the error to {error*self.scale:.1f} arcseconds. Guiding stopped. Check calibration and mount response."
            self.log_event("runaway_corrections",detail)
            raise ValueError(detail)
        self.settled_since = (self.settled_since or now) if within else None
        correction = []
        for i,(algorithm,aggression) in enumerate(((profile.ra_algorithm, profile.aggressiveness_ra),
                                                   (profile.dec_algorithm, profile.aggressiveness_dec))):
            maximum = ((profile.max_ra_ms if i==0 else profile.max_dec_ms) or profile.max_pulse)/1000
            value = self.axes[i].correction(error_seconds[i],now,algorithm,aggression,profile.min_move/rates[i],
                                           profile.period,profile.exposure,maximum,
                                           hysteresis=profile.ra_hysteresis,fast_switch=profile.resist_fast_switch)
            if i==1:
                if profile.dec_mode=="off" or (profile.dec_mode=="north" and value<0) or (profile.dec_mode=="south" and value>0):
                    value = 0.
                sign = int(np.sign(value))
                if sign and self.dec_sign and sign!=self.dec_sign:
                    value = np.copysign(min(maximum,abs(value)+profile.dec_backlash_ms/1000),value)
                if sign:
                    self.dec_sign = sign
            sent_ms = await self.pulse(i,value)
            correction.append(round(value*1000) if sent_ms is None else sent_ms)
        self.last_correction_error = error if any(correction) else None
        self.record({"utc":time.time(),"ra":float(error_px[0]*self.scale),"dec":float(error_px[1]*self.scale),
                             "dx":float(delta[0]),"dy":float(delta[1]),"snr":snr,"ra_ms":correction[0],"dec_ms":correction[1],
                             "stars":self.star_set.last_used if self.star_set else 1,
                             "ra_correction":correction[0]*rates[0]*self.scale/1000,
                             "dec_correction":correction[1]*rates[1]*self.scale/1000})

    async def calibrate(self, measure):
        """PHD2 calibration: West, East back, clear Dec backlash, North, South back.

        Each axis rate is the distance travelled divided by the total pulse
        time (PHD2), so frame-to-frame seeing jitter at long focal lengths does
        not invalidate the calibration. Sanity checks are advisories, as in
        PHD2, unless the result is unusable."""
        settings = self.profile
        status = self.calibration_status or {}
        step = (status.get("ra_ms") or settings.calibration_ms)/1000
        distance = settings.calibration_distance
        declination = (self.context or {}).get("declination")
        self.calibration_trace = []
        warnings = []
        stars = await measure()
        for _ in range(4):
            if stars:break
            stars = await measure()
        if not stars:
            raise ValueError("No usable stars for calibration")
        height, width = self.frame.shape[:2]
        primary = calibration_reference(stars, width, height) if self.selection is None else \
            select_primary(stars, width, height, settings.search_radius, self.selection)
        self.star_set = GuideStarSet(stars, primary, search_radius=settings.search_radius)
        if not settings.multi_star:
            self.star_set.stars = self.star_set.stars[:1]
            self.star_set.MAXIMUM = 1
        self.last = np.zeros(2)
        rate = status.get("guide_rate") or .5
        expected_step = step*15*rate/self.scale
        radius = max(settings.search_radius, 2*expected_step+8)

        async def locate(label):
            for _ in range(3):
                if self.stop.is_set():
                    raise acquisition.Cancelled("Calibration stopped")
                shift, _ = self.star_set.update(await measure(), self.last, radius)
                if shift is not None:
                    self.last = shift
                    return shift.copy()
            raise ValueError(f"{label}: the guide star was lost for three frames")

        async def steady(label):
            # Endpoints are averaged over two frames to tame seeing.
            return (await locate(label)+await locate(label))/2

        async def travel(axis, sign, label, origin, stage):
            steps, seconds, position = 0, 0., origin
            samples = [(0., origin)]
            while np.linalg.norm(position-origin) < distance:
                if steps >= CALIBRATION_MAX_STEPS:
                    moved = float(np.linalg.norm(position-origin))
                    if moved < .4*distance:
                        raise ValueError(f"{label} calibration failed: the star moved only {moved:.1f} px in "
                                         f"{steps} steps of {step*1000:.0f} ms. Check the guide cable or driver, "
                                         "the guide rate and (for Dec) the Dec clutch.")
                    warnings.append(f"{label} reached only {moved:.1f} of {distance} px in {steps} steps")
                    break
                sent = abs(await self.pulse(axis, sign*step))/1000
                if sent <= 0:
                    raise ValueError("Mount did not confirm a calibration pulse")
                steps += 1
                seconds += sent
                position = await locate(f"{label} calibration")
                samples.append((seconds, position))
                self.log_event("calibration_pulse",f"{label} {sign:+d} {sent*1000:.0f} ms, x={position[0]:.2f}, y={position[1]:.2f}")
                self.calibration_trace.append({"axis": axis, "stage": stage, "step": steps, "x": float(position[0]),
                                               "y": float(position[1]), "pulse_ms": round(sent*1000)})
            samples.append((seconds, await locate(f"{label} calibration")))
            return fit_rate(samples), steps, seconds

        def fit_rate(samples):
            times = np.array([item[0] for item in samples])
            positions = np.array([item[1] for item in samples])
            centered = times-times.mean()
            return centered@(positions-positions.mean(axis=0))/(centered@centered)

        async def go_back(axis, sign, seconds, measure_return=False):
            remaining = seconds
            samples = [(0.,self.last.copy())]
            elapsed = 0.
            while remaining > 1e-3:
                if self.stop.is_set():
                    raise acquisition.Cancelled("Calibration stopped")
                chunk = min(step, remaining)
                sent = abs(await self.pulse(axis, sign*chunk))/1000
                if sent <= 0:
                    raise ValueError("Mount did not confirm a calibration return pulse")
                remaining -= sent
                elapsed += sent
                if measure_return:
                    try:
                        position = await locate("RA east return")
                    except ValueError:
                        warnings.append("RA return star lost; using the measured West calibration")
                        measure_return = False
                        samples = []
                    else:
                        samples.append((elapsed,position))
                        self.calibration_trace.append({"axis":axis,"stage":"east","step":len(samples)-1,
                                                       "x":float(position[0]),"y":float(position[1]),"pulse_ms":round(sent*1000)})
            return fit_rate(samples) if measure_return and len(samples)>=4 else None

        # Measure West and East at the same cadence. Their signed average
        # separates guide response from the underlying RA tracking drift.
        start = await steady("RA calibration")
        ra_west, ra_steps, ra_seconds = await travel(0, 1, "RA", start, "west")
        ra_east = await go_back(0, -1, ra_seconds, measure_return=True)
        ra_vector = ra_west
        if ra_east is not None and np.dot(ra_west,ra_east)<0 and np.linalg.norm(ra_east)>.25*np.linalg.norm(ra_west):
            ra_vector = (ra_west-ra_east)/2
            self.log_event("calibration_ra_rates",f"West {np.linalg.norm(ra_west)*self.scale:.2f}, East {np.linalg.norm(ra_east)*self.scale:.2f}, drift-compensated RA {np.linalg.norm(ra_vector)*self.scale:.2f} arcsec/s")
        elif ra_east is not None:
            warnings.append("RA east return did not measure reliable opposite motion; using West calibration")
        else:
            self.last = start.copy()
        ra_unit = ra_vector/np.linalg.norm(ra_vector)
        normal = np.array([-ra_unit[1], ra_unit[0]])

        # Dec backlash: North pulses until three consecutive moves register
        # (PHD2 CLEAR_BACKLASH), up to 60 s of pulses.
        clear_origin = await steady("Dec backlash clearing")
        dec_sign = 1
        for dec_sign in (1,-1):
            position = clear_origin
            accepted, clearing_seconds, clearing_steps = 0, 0., 0
            progress = []
            while accepted < 3 and clearing_seconds < 60 and clearing_steps < CALIBRATION_MAX_STEPS:
                clear_step = min(max(step,.25),step*3) if clearing_steps >= 12 else step
                sent = abs(await self.pulse(1, dec_sign*clear_step))/1000
                if sent <= 0:
                    raise ValueError("Mount did not confirm a calibration pulse")
                clearing_seconds += sent
                clearing_steps += 1
                position = await locate("Dec backlash clearing")
                progress.append(float((position-clear_origin)@normal))
                track = [0.]+progress
                if len(track) >= 4:
                    recent = np.diff(track[-4:])
                    direction = np.sign(track[-1]-track[-4])
                    accepted = 3 if (np.all(recent*direction > 0) and
                                    abs(track[-1]-track[-4]) >= 2*expected_step and abs(track[-1]) >= 3) else 0
                self.calibration_trace.append({"axis":1,"stage":"backlash","step":clearing_steps,"x":float(position[0]),
                                               "y":float(position[1]),"pulse_ms":round(sent*1000)})
            moved = abs(progress[-1]) if progress else 0.
            if accepted >= 3 or moved >= 3:
                break
            clear_origin = await steady("Dec backlash clearing")
        else:
            raise ValueError("Dec calibration failed: the star did not move North or South while clearing backlash. Check the Dec clutch, guide cable and driver.")
        if accepted < 3:
            warnings.append(f"Dec backlash clearing did not see three steady moves in {clearing_seconds:.0f} s")
        self.measured_backlash = round(max(0., clearing_seconds-3*step)*1000)

        dec_vector, dec_steps, dec_seconds = await travel(1, dec_sign, "Dec", position, "north" if dec_sign>0 else "south")
        dec_vector *= dec_sign
        if settings.assume_dec_orthogonal:
            dec_vector = (dec_vector@normal)*normal
        await go_back(1, -dec_sign, dec_seconds+clearing_seconds)
        self.last = clear_origin.copy()

        matrix = np.column_stack((ra_vector, dec_vector))
        lengths = np.linalg.norm(matrix, axis=0)
        if np.any(lengths <= 0) or abs(np.linalg.det(matrix)) < 1e-9:
            raise ValueError("Calibration axes are parallel. Check the guide pulses and the star field")
        angle = np.degrees(np.arccos(np.clip(abs(ra_vector@dec_vector)/(lengths[0]*lengths[1]), 0, 1)))
        orthogonality = 90-angle
        # PHD2 calibration advisories.
        if ra_steps < 4 or dec_steps < 4:
            warnings.append(f"Few calibration steps (RA {ra_steps}, Dec {dec_steps}); PHD2 recommends at least 8")
        if orthogonality > 12.5:
            warnings.append(f"RA and Dec axes are {orthogonality:.1f}° from perpendicular. "
                            "Recalibrate, or enable 'Assume Dec orthogonal to RA' if RA drift disturbs Dec calibration")
        if orthogonality > 40:
            raise ValueError(f"Calibration axes are {orthogonality:.0f}° from perpendicular, which is not usable. "
                             "Recalibrate with a steadier star or enable 'Assume Dec orthogonal to RA'")
        ratio = float(lengths[0]/lengths[1])
        expected_ratio = float(np.cos(np.radians(declination))) if declination is not None else None
        if declination is not None and abs(declination) < 60:
            if abs(ratio-expected_ratio) > .2:
                warnings.append(f"RA/Dec rate ratio {ratio:.2f} differs from the expected {expected_ratio:.2f} "
                                "at this declination. Check the guide rates and Dec backlash")
        self.calibration_status = {**status, "ra_steps": ra_steps, "dec_steps": dec_steps,
            "ra_rate": round(float(lengths[0]*self.scale), 3), "dec_rate": round(float(lengths[1]*self.scale), 3),
            "ra_angle": round(float(np.degrees(np.arctan2(ra_vector[1], ra_vector[0]))), 1),
            "dec_angle": round(float(np.degrees(np.arctan2(dec_vector[1], dec_vector[0]))), 1),
            "orthogonality_error": round(float(orthogonality), 1), "backlash_ms": self.measured_backlash,
            "rate_ratio":ratio,"expected_rate_ratio":expected_ratio,
            "warnings": warnings, "saved": False}
        for warning in warnings:
            self.log_event("calibration_advisory", warning)
        self.store_matrix(matrix)
        self.calibration_status["saved"] = True

    def store_matrix(self, matrix):
        with connection() as db:
            db.execute("""INSERT OR REPLACE INTO guide_calibrations(profile_id,context,matrix,created)
                          VALUES(?,?,?,?)""",(self.ident,json.dumps(self.context),json.dumps(matrix.tolist()),time.time()))
        self.matrix = matrix
        self.fresh_calibration = self.ident

    async def stop_capture(self):
        if self.alive:
            self.stop.set()
            await self.task

    async def wait_for_tracking(self, stop):
        freshness = max(5, 3 * (self.profile.max_exposure if self.profile.auto_exposure else self.profile.exposure))
        deadline = time.monotonic() + self.profile.settle_timeout
        while time.monotonic() < deadline:
            acquisition.motion.ensure_not_cancelled(stop)
            if not self.alive or self.mode != "Guiding":
                raise ValueError(self.error or "Guiding stopped before the next exposure")
            if self.tracking_only or self.calibration_verified and self.last_match and time.monotonic() - self.last_match <= freshness:
                return
            await asyncio.sleep(.25)
        raise ValueError(self.error or "Guiding has no verified, recent guide measurement")

    async def settle(self, stop):
        if not self.calibration_verified and not self.dithering:
            verification_deadline = time.monotonic()+max(60, 12*self.profile.max_exposure)
            while self.alive and self.mode=="Guiding" and not self.calibration_verified and not self.tracking_only:
                acquisition.motion.ensure_not_cancelled(stop)
                if time.monotonic()>=verification_deadline:
                    raise ValueError("Guiding calibration verification timed out")
                await asyncio.sleep(.25)
        timeout = self.profile.dither_timeout if self.dithering else self.profile.settle_timeout
        duration = self.profile.dither_settle if self.dithering else self.profile.settle_seconds
        deadline = time.monotonic()+timeout
        while time.monotonic()<deadline:
            acquisition.motion.ensure_not_cancelled(stop)
            if not self.alive or self.mode!="Guiding":
                raise ValueError(self.error or "Guiding stopped before settling")
            if self.tracking_only:
                self.dithering = False
                return
            fresh = time.time()-self.frame_stamp < self.profile.max_exposure+self.profile.timeout
            if self.calibration_verified and fresh and self.settled_since is not None and time.monotonic()-self.settled_since>=duration:
                self.dithering = False
                return
            await asyncio.sleep(.25)
        if self.dithering:
            self.dithering = False
            acquisition.motion.ensure_not_cancelled(stop)
            if self.alive and self.mode == "Guiding" and self.profile.dither_timeout_action == "continue":
                logging.getLogger(__name__).warning("Dither settle timeout. Continuing acquisition.")
                return
            raise ValueError("Dithering did not settle within the configured timeout")
        raise ValueError(self.error or "Guiding did not settle. Acquisition stopped before the next exposure.")



@dataclass
class CalibrationSlew:
    task: asyncio.Task | None = None
    stop: asyncio.Event | None = None


calibration_slew = CalibrationSlew()


def calibration_target(location, stamp, minimum_altitude, pier=None):
    # INDI east pier points west of the meridian, and west pier points east.
    now = TETE(obstime=stamp,location=location)
    offset = -4 if pier == 0 else 4
    ra = stamp.sidereal_time("apparent",longitude=location.lon)+offset*u.deg
    target = SkyCoord(ra=ra,dec=0*u.deg,frame=now)
    altitude = target.transform_to(AltAz(obstime=stamp,location=location)).alt.deg
    if altitude < max(15,minimum_altitude):
        raise ValueError("The celestial equator is below the safe altitude for this site")
    if target.separation(get_sun(stamp).transform_to(now)).deg < 25:
        raise ValueError("The calibration position is too close to the Sun")
    return target.icrs


async def profile_calibration_step(profile, *, scale=None):
    """PHD2 calibration step from focal length, guide pixel size, binning,
    guide rate and the mount's current declination."""
    path = f"/devices/telescope/{profile.mount}/"
    _, device, _, _ = local_indi.selected(local_indi.URL, path + "connected")
    control = await local_indi.get(local_indi.URL, path + "motioncontrols")
    rates = control.get("axis_guide_rates") or {}
    ra, dec = (rates.get(axis) or control.get("guide_rate") for axis in ("ra", "dec"))
    if not ra and not dec:
        raise ValueError("The mount has not reported its pulse-guide rate")
    if ra and dec and abs(ra-dec) > .001:
        raise ValueError(f"Mount guide rates differ (RA {ra:g}×, DEC {dec:g}×). Set the same guide rate for both axes before calibration.")
    rate = max(value for value in (ra, dec) if value)
    if scale is None:
        guide = acquisition.Camera(local_indi.URL, profile.camera)
        scale = float(await guide.read("pixelsizex")) * profile.binning * 206.265 / profile.focal_length
    declination = 0.
    with suppress(ValueError, local_indi.Unsupported):
        declination = float(await local_indi.get(local_indi.URL, path + "declination") or 0)
    limit = 60000
    for field, positive, negative in PULSE:
        vector = local_indi.writable_vector(device, field)
        if not {positive, negative} <= vector.keys():
            raise ValueError("The mount does not expose timed guide pulses on both axes")
        bounds = [local_indi.getfloat(vector.member(key).max) for key in (positive, negative)]
        limit = min([limit] + [int(bound) for bound in bounds if np.isfinite(bound) and bound >= 1])
    step = min(limit, phd2_calibration_step(scale, rate, declination, profile.calibration_distance))
    return {"ra_ms": step, "dec_ms": step, "steps": 12, "distance": profile.calibration_distance,
            "scale": round(scale, 3), "guide_rate": rate, "declination": round(declination, 1), "saved": False}


async def run_assisted_calibration(ident, profile, mount, target, stop, pier=None):
    try:
        await profile_calibration_step(profile)
        async with local_indi.same_pier_slew(local_indi.URL, mount.path, pier):
            await mount.slew(target,stop,expected_pier=pier)
            acquisition.motion.ensure_not_cancelled(stop)
            if pier is not None and await mount.read("sideofpier") != pier:
                raise ValueError("The mount did not stay on the selected pier side. Calibration stopped before guide pulses.")
        await guider.configure(ident,profile,"Calibrating")
        await guider.task
    except Exception as exc:
        guider.error = "" if stop.is_set() else str(exc)
        guider.mode = "Error" if guider.error else "Idle"
    finally:
        if acquisition.coordinator.mount_job=="guide-calibration":
            acquisition.coordinator.mount_job = None
        calibration_slew.task = None


@router.post("/calibration/assist")
async def assisted_calibration(data: GuideAction):
    from .astronomy import saved_location

    if not data.confirm_slew:
        raise HTTPException(422,"Confirm that the mount may slew to the calibration position")
    coordinator = acquisition.coordinator
    async with coordinator.controls:
        if guider.alive or coordinator.active or coordinator.mount_job or coordinator.manual_hold:
            raise HTTPException(409,"Stop guiding and acquisition before assisted calibration")
        with connection() as db:
            row = db.execute("SELECT settings FROM guide_profiles WHERE id=?",(data.profile,)).fetchone()
            rig = db.execute("SELECT configuration FROM rig_profiles WHERE id=?",(data.rig_profile,)).fetchone()
        if not row:
            raise HTTPException(404,"Select a saved guiding profile")
        profile = GuideProfile.model_validate_json(row[0])
        location = None
        minimum_altitude = 15.
        if rig:
            configuration = json.loads(rig[0])
            location = configuration.get("location") or location
            minimum_altitude = configuration.get("minimum_altitude",minimum_altitude)
        if location is None:
            try:
                location = saved_location()
            except HTTPException as exc:
                raise HTTPException(409, "Save the observing location in Device Management before calibrating") from exc
        try:
            devices = await local_indi.devices(local_indi.URL)
            if not any(d["DeviceNumber"] == profile.camera and d["DeviceType"] == "camera"
                       and d["Connected"] for d in devices):
                raise ValueError("Connect the guide camera assigned to this guiding profile")
            guide = acquisition.Camera(local_indi.URL,profile.camera)
            if await guide.read("camerastate") != 0:
                raise ValueError("Wait for the guide camera to become idle")
            identity = await acquisition.motion.identity(local_indi.URL,"telescope",profile.mount)
            mount = acquisition.motion.Mount(local_indi.URL,acquisition.motion.MountConfig(
                server_id=1,number=profile.mount,identity=identity,**location))
            await mount.preflight()
            pier = None
            if data.use_current_pier:
                try:
                    pier = await mount.read("sideofpier")
                except local_indi.Unsupported:
                    pier = None
                if pier not in (0, 1):
                    raise ValueError("The mount has no known pier side. Select a known mount position or uncheck Use current side of pier.")
            target = await asyncio.to_thread(calibration_target,mount.location,Time.now(),minimum_altitude,pier)
            if rig and configuration.get("slots", {}).get("mount") == profile.mount:
                rate = configuration.get("guide_rate")
                if rate is not None:
                    controls = await mount.read("motioncontrols")
                    if rate in controls["guide_rates"] and rate != controls["guide_rate"]:
                        await local_indi.put(local_indi.URL, mount.path + "guiderate", Rate=rate)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        guider.mode = "Slewing to calibrate"
        guider.error = ""
        guider.calibration_status = None
        guider.calibration_trace = []
        coordinator.mount_job = "guide-calibration"
        calibration_slew.stop = asyncio.Event()
        calibration_slew.task = asyncio.create_task(run_assisted_calibration(data.profile,profile,mount,target,calibration_slew.stop,pier))
    return {"state":guider.mode}


guider = Guider()

async def stop_all():
    task = calibration_slew.task
    if task:
        calibration_slew.stop.set()
    await guider.stop_capture()
    if task:
        await task



@router.get("/calibration/step/{ident}")
async def calibration_step(ident: int):
    with connection() as db:
        row = db.execute("SELECT settings FROM guide_profiles WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise HTTPException(404, "Select a saved guiding profile")
    try:
        return await profile_calibration_step(GuideProfile.model_validate_json(row[0]))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("")
def status():
    with connection() as db:
        profiles = [{"id":row[0], "reverse_dec_after_flip":json.loads(row[1]).get("auto_flip_dec",True), **json.loads(row[1]), "calibration_saved": bool(row[2]), "calibration_created": row[2]}
                    for row in db.execute("""SELECT p.id,p.settings,c.created FROM guide_profiles p
                    LEFT JOIN guide_calibrations c ON c.profile_id=p.id ORDER BY p.modified DESC""")]
    history = list(guider.history)
    rms = {axis:float(np.sqrt(np.mean([row[axis]**2 for row in history]))) if history else None for axis in ("ra","dec")}
    return {"session":guider.session_id,"state":guider.mode,"error":guider.error,"profile":guider.ident,"profiles":profiles,
            "calibration_verified":guider.calibration_verified,"tracking_only":guider.tracking_only,"no_stars_seconds":max(0,time.monotonic()-guider.no_stars_since) if guider.no_stars_since is not None else 0,"dark":guider.dark_filename,"backlash_ms":guider.measured_backlash,"calibrated":guider.matrix is not None,"calibration_result":guider.calibration_status,"calibration":guider.calibration_trace,"history":history,
            "rms":rms,"scale":guider.scale,"stars":guider.stars,"frame_stamp":guider.frame_stamp,
            "guide_stars":guider.star_set.positions(guider.last) if guider.star_set else [],
            "promotions":guider.star_set.promotions if guider.star_set else 0,
            "width":guider.frame.shape[1] if guider.frame is not None else None,
            "height":guider.frame.shape[0] if guider.frame is not None else None}


@router.delete("/calibration/{ident}")
async def delete_calibration(ident: int):
    async with acquisition.coordinator.controls:
        if guider.alive or acquisition.coordinator.active or acquisition.coordinator.mount_job:
            raise HTTPException(409, "Stop guiding and acquisition before deleting calibration")
        with connection() as db:
            db.execute("DELETE FROM guide_calibrations WHERE profile_id=?", (ident,))
        if guider.ident == ident:
            guider.matrix = None
            guider.fresh_calibration = None
            guider.calibration_status = None
    return {"deleted": True}


@router.post("/profile")
async def save_profile(profile: GuideProfile):
    if guider.alive:
        raise HTTPException(409,"Stop guiding before editing a guide profile")
    with connection() as db:
        db.execute("""INSERT INTO guide_profiles(name,camera,mount,settings,modified) VALUES(?,?,?,?,?)
                      ON CONFLICT(name,camera,mount) DO UPDATE SET settings=excluded.settings,modified=excluded.modified""",
                   (profile.name.strip(),profile.camera,profile.mount,profile.model_dump_json(),time.time()))
        ident = db.execute("SELECT id FROM guide_profiles WHERE name=? AND camera=? AND mount=?",
                           (profile.name.strip(),profile.camera,profile.mount)).fetchone()[0]
    return {"id":ident}


@router.get("/logs")
def guiding_logs():
    from .guide_logs import sessions
    return sessions()


@router.get("/logs/{ident}")
def inspect_log(ident: int):
    from .guide_logs import inspect
    return inspect(ident)


@router.get("/logs/{ident}/phd2")
def phd2_log(ident: int):
    from .guide_logs import export
    return export(ident)


@router.get("/sessions/{ident}/assistant")
def assistant_report(ident: int):
    from scipy.signal import lombscargle

    with connection() as db:
        session = db.execute("SELECT mode FROM guide_sessions WHERE id=?",(ident,)).fetchone()
        samples = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM guide_samples WHERE session_id=? ORDER BY utc",(ident,))]
    if not session or session[0]!="Assistant" or len(samples)<8:
        raise HTTPException(409,"Run at least eight exposures with Measure drift to generate an assistant report")
    times = np.array([row["utc"] for row in samples])
    times -= times[0]
    output = {"duration":float(times[-1]),"samples":len(samples)}
    for axis in ("ra","dec"):
        values = np.array([row[axis] for row in samples])
        slope,intercept = np.polyfit(times,values,1)
        residual = values-(times*slope+intercept)
        output[axis] = {"drift_arcsec_min":float(slope*60),"peak_to_peak_arcsec":float(np.ptp(values)),
                        "fast_motion_arcsec":float(np.std(np.diff(residual))/np.sqrt(2))}
        if axis=="ra" and times[-1]>=90 and np.std(residual)>0:
            periods = np.linspace(20,times[-1]/2,256)
            power = lombscargle(times,residual,2*np.pi/periods,normalize=True)
            peak = int(np.argmax(power))
            if power[peak]>.3:
                output["candidate_period_s"] = float(periods[peak])
    return output


@router.get("/sessions/{ident}/csv")
def session_report(ident: int):
    import csv
    with connection() as db:
        if not db.execute("SELECT 1 FROM guide_sessions WHERE id=?",(ident,)).fetchone():
            raise HTTPException(404,"Guiding session not found")
        samples = db.execute("SELECT payload FROM guide_samples WHERE session_id=? ORDER BY utc",(ident,)).fetchall()
    output=io.StringIO()
    writer=csv.DictWriter(output,extrasaction="ignore",fieldnames=["utc","ra","dec","snr","ra_ms","dec_ms","ra_correction","dec_correction"])
    writer.writeheader()
    writer.writerows(json.loads(row[0]) for row in samples)
    return Response(output.getvalue(), media_type="text/csv", headers={"Content-Disposition":f'attachment; filename="guiding-{ident}.csv"'})


@router.get("/dark/{filename}")
def export_dark(filename: str):
    from fastapi.responses import FileResponse
    with connection() as db:
        row = db.execute("SELECT filename FROM guide_darks WHERE filename=?",(filename,)).fetchone()
    if not row:
        raise HTTPException(404,"Master dark not found")
    return FileResponse(dark_directory()/row[0],media_type="application/fits",filename="guide-master-dark.fits")


@router.get("/calibration/inputs")
async def calibration_inputs(camera: int, mount: int):
    try:
        guide = acquisition.Camera(local_indi.URL, camera)
        base = f"/devices/telescope/{mount}/"
        pixels = await guide.read("pixelsizex")
        declination = await local_indi.get(local_indi.URL,base+"declination")
        control = await local_indi.get(local_indi.URL,base+"motioncontrols")
        return {"pixel_size":pixels,"declination":declination,"guide_rate":control.get("guide_rate")}
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


@router.get("/frame/{kind}")
def frame(kind: Literal["jpeg","fits"]):
    if guider.frame is None:
        raise HTTPException(404,"Start looping to capture a guide frame")
    if kind=="jpeg":
        if guider.jpeg is None:
            raise HTTPException(404,"The first guide preview is being generated")
        return Response(guider.jpeg,media_type="image/jpeg",headers={"Cache-Control":"no-store"})
    buffer = io.BytesIO()
    header = fits.Header({"DATE-OBS":datetime.fromtimestamp(guider.frame_stamp,timezone.utc).isoformat()})
    fits.writeto(buffer,guider.frame,header)
    return Response(buffer.getvalue(),media_type="application/fits",
                    headers={"Content-Disposition":'attachment; filename="guide-frame.fits"'})


@router.post("/calibration/manual")
async def manual_calibration(data: ManualCalibration):
    async with acquisition.coordinator.controls:
        if guider.alive or acquisition.coordinator.active or acquisition.coordinator.mount_job:
            raise HTTPException(409,"Finish active hardware operations before saving calibration")
        with connection() as db:
            row = db.execute("SELECT settings FROM guide_profiles WHERE id=?",(data.profile,)).fetchone()
        if not row:
            raise HTTPException(404,"Guiding profile not found")
        state = Guider()
        state.profile = GuideProfile.model_validate_json(row[0])
        state.ident = data.profile
        try:
            await state.check_mount()
            state.context = await state.calibration_context()
            samples = [[(sample.seconds,(sample.x,sample.y)) for sample in values] for values in (data.ra,data.dec)]
            matrix = calibration_matrix(*samples)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        state.store_matrix(matrix)
        return {"matrix":matrix.tolist()}


class GuideTuning(BaseModel):
    aggressiveness_ra: float = Field(ge=.1,le=1)
    aggressiveness_dec: float = Field(ge=.1,le=1)
    dec_mode: Literal["auto","north","south","off"]


@router.post("/tune")
async def tune(data: GuideTuning):
    async with acquisition.coordinator.controls:
        if guider.mode not in ("Guiding","Paused") or not guider.alive:
            raise HTTPException(409,"Start guiding before tuning live corrections")
        with connection() as db:
            row = db.execute("SELECT settings FROM guide_profiles WHERE id=?",(guider.ident,)).fetchone()
            if not row:
                raise HTTPException(404,"Guiding profile not found")
            settings = GuideProfile.model_validate_json(row[0]).model_copy(update=data.model_dump())
            db.execute("UPDATE guide_profiles SET settings=? WHERE id=?",(settings.model_dump_json(),guider.ident))
        guider.profile = guider.profile.model_copy(update=data.model_dump())
    return data


@router.post("/manual-pulse")
async def manual_pulse(data: GuideAction):
    if data.direction is None:
        raise HTTPException(422,"Select a pulse direction")
    coordinator = acquisition.coordinator
    async with coordinator.controls:
        if guider.alive or coordinator.active or coordinator.mount_job or coordinator.manual_hold:
            raise HTTPException(409,"Stop guiding and acquisition before sending a manual pulse")
        with connection() as db:
            row = db.execute("SELECT settings FROM guide_profiles WHERE id=?",(data.profile,)).fetchone()
        if not row:
            raise HTTPException(404,"Select a saved guide profile")
        session = Guider()
        session.profile = GuideProfile.model_validate_json(row[0])
        axis = 0 if data.direction in ("east","west") else 1
        sign = 1 if data.direction in ("west","north") else -1
        try:
            await session.pulse(axis,sign*data.pulse_ms/1000)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
    return {"direction":data.direction,"pulse_ms":data.pulse_ms}


@router.post("/dither")
async def dither_now(data: GuideAction):
    coordinator = acquisition.coordinator
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job:
            raise HTTPException(409,"Wait for active exposures before dithering")
        if guider.mode != "Guiding" or not guider.alive:
            raise HTTPException(409,"Start guiding before dithering")
        try:
            dither(guider.profile.dither_pixels,guider.profile.dither_ra_only)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        coordinator.mount_job = "manual-dither"
    try:
        await guider.settle(guider.stop)
    except (ValueError, acquisition.Cancelled) as exc:
        raise HTTPException(409,str(exc)) from exc
    finally:
        if coordinator.mount_job=="manual-dither":
            coordinator.mount_job = None
    return {"state":guider.mode}


class MeridianSettings(BaseModel):
    profile: int = Field(ge=1)
    reverse_dec_after_flip: bool


@router.post("/meridian")
async def meridian_settings(data: MeridianSettings):
    """PHD2 'Reverse Dec output after meridian flip', editable while guiding."""
    with connection() as db:
        row = db.execute("SELECT settings FROM guide_profiles WHERE id=?", (data.profile,)).fetchone()
        if not row:
            raise HTTPException(404, "Guiding profile not found")
        settings = GuideProfile.model_validate_json(row[0]).model_copy(
            update={"reverse_dec_after_flip": data.reverse_dec_after_flip})
        db.execute("UPDATE guide_profiles SET settings=?,modified=? WHERE id=?",
                   (settings.model_dump_json(), time.time(), data.profile))
    if guider.ident == data.profile and guider.profile is not None:
        guider.profile = guider.profile.model_copy(update={"reverse_dec_after_flip": data.reverse_dec_after_flip})
    return {"reverse_dec_after_flip": data.reverse_dec_after_flip}


@router.post("/{action}")
async def command(action: str, data: GuideAction):
    async with acquisition.coordinator.controls:
        try:
            if action=="stop":
                await stop_all()
                guider.no_stars_since = None
                guider.tracking_only = False
            elif action=="select" and data.x is not None and data.y is not None and guider.mode in ("Looping","Idle"):
                guider.selection = (data.x,data.y)
            elif action=="pause" and guider.mode=="Guiding":
                guider.mode = "Paused"
                guider.settled_since = None
            elif action=="resume" and guider.mode=="Paused":
                guider.mode = "Guiding"
            elif action in ("loop","calibrate","start","assistant","collect-dark"):
                if action=="collect-dark" and not data.capped:
                    raise ValueError("Cover the guide camera before collecting dark frames")
                if acquisition.coordinator.mount_job or acquisition.coordinator.manual_hold:
                    raise ValueError("Wait for the current mount operation")
                with connection() as db:
                    row = db.execute("SELECT settings FROM guide_profiles WHERE id=?",(data.profile,)).fetchone()
                if not row:
                    raise ValueError("Select a saved guiding profile")
                profile = GuideProfile.model_validate_json(row[0])
                if (local_indi.URL,profile.camera) in acquisition.coordinator.video_cameras:
                    raise ValueError("Stop video capture before using this camera for guiding")
                await guider.configure(data.profile,profile,
                                       {"loop":"Looping","calibrate":"Calibrating","start":"Guiding","assistant":"Assistant","collect-dark":"Dark collection"}[action],data.dark_count,data.assistant_seconds)
            else:
                raise ValueError("This guiding action is unavailable in the current state")
        except (ValueError,OSError) as exc:
            raise HTTPException(409,str(exc)) from exc
    return {"state":guider.mode}


def dither(distance, ra_only):
    angle = np.random.uniform(0,2*np.pi)
    offset = np.array([np.sign(np.cos(angle)),0]) if ra_only else np.array([np.cos(angle),np.sin(angle)])
    if guider.tracking_only:
        return
    if guider.matrix is None:
        raise ValueError("Dither requires valid calibration")
    if ra_only or guider.profile.dec_mode in ("off","north","south"):
        offset = np.array([np.sign(np.cos(angle)),0])
    magnitude = float(np.random.uniform(.25,1))*distance
    shift = guider.matrix @ (offset/np.linalg.norm(guider.matrix,axis=0))
    guider.target = guider.last + magnitude*shift/np.linalg.norm(shift)
    guider.dithering = True
    guider.last_correction_error = None
    guider.divergent_corrections = 0
    guider.settled_since = None
