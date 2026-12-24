"""INDI mount motion and plate-solve verification."""
import asyncio
import logging
import json
import re
import time
from datetime import datetime, timedelta, timezone

import astropy.units as u
from astropy.coordinates import AltAz, EarthLocation, SkyCoord, TETE
from astropy.time import Time
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from . import local_indi
from .database import connection


class Pointing(BaseModel):
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)

    def sky(self):
        return SkyCoord(self.ra*u.deg, self.dec*u.deg, frame="icrs")


class SolveFilter(BaseModel):
    narrowband: bool = False
    exposure: float | None = Field(default=None, gt=0, le=120)
    gain: int | None = Field(default=None, ge=0, le=1000000)


class SolveDefaults(SolveFilter):
    exposure: float = Field(default=3, gt=0, le=120)
    narrowband: bool = False
    narrowband_exposure: float = Field(default=20, gt=0, le=120)
    narrowband_gain: int | None = Field(default=None, ge=0, le=1000000)
    retries: int = Field(default=3, ge=1, le=20)
    narrowband_retries: int = Field(default=6, ge=1, le=20)


def solve_defaults():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='centering_solve_defaults'").fetchone()
    return SolveDefaults.model_validate_json(row[0]) if row else SolveDefaults()


class MountConfig(BaseModel):
    server_id: int = Field(ge=1)
    number: int = Field(ge=0)
    latitude: float = Field(gt=-90, lt=90)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(ge=-500, le=10000)
    minimum_altitude: float | None = Field(default=None, ge=0, le=90)
    optical_multiplier: float = Field(default=1, gt=0, le=20)
    telescope_id: int | None = Field(default=None, ge=1)
    solve_focal_mm: float | None = Field(default=None, gt=0, le=50000)
    solve_exposure: float = Field(default=3, gt=0, le=120)
    solve_filterwheel: int | None = Field(default=None, ge=1)
    solve_filter_slot: int | None = Field(default=None, ge=0, le=63)
    solve_filters: dict[int, SolveFilter] = Field(default_factory=dict)
    pointing_tolerance_arcsec: float = Field(default=30, gt=0, le=1800)
    identity: str = ""

    @model_validator(mode="before")
    @classmethod
    def convert_legacy_tolerance(cls, values):
        if isinstance(values,dict) and "pointing_tolerance_arcsec" not in values and "pointing_tolerance_arcmin" in values:
            return {**values,"pointing_tolerance_arcsec":float(values["pointing_tolerance_arcmin"])*60}
        return values


class PolarConfig(BaseModel):
    degrees: float = Field(default=10, ge=5, le=30)
    direction: int = Field(default=1, ge=-1, le=1)


async def identity(url, kind, number):
    devices = await local_indi.devices(url)
    for item in devices:
        if item["DeviceType"].lower() == kind and item["DeviceNumber"] == number:
            value = item.get("UniqueID")
            if value:
                return str(value).lower()
    raise ValueError(f"Configured {kind} has no stable device identity")


def ensure_not_cancelled(stop):
    if stop.is_set():
        from .acquisition import Cancelled
        raise Cancelled("Acquisition cancelled")


async def require_idle_guider():
    from .guiding import guider
    if guider.moves_mount:
        raise ValueError("Stop guiding or calibration before moving the mount")


def select_slew_rate(rates, correction_deg=None):
    """Choose from the driver’s advertised slow-to-fast slew rates."""
    def speed(item):
        key = (item["label"]+" "+item["id"]).casefold()
        number = re.search(r"(\d+(?:\.\d+)?)\s*[x×]",key)
        if number:
            return float(number.group(1))
        for name, rank in (("max",1e9),("high",1e9),("find",100),("center",15),("guide",1)):
            if name in key:
                return rank
        return rates.index(item)+1

    ordered = sorted(rates,key=speed)
    if not ordered:
        return None
    if correction_deg is None or correction_deg>=3 or len(ordered)==1:
        return ordered[-1]["id"]
    if correction_deg<=.15:
        return ordered[0]["id"]
    fraction = 1/3 if correction_deg<=.5 else 2/3
    return ordered[min(len(ordered)-2,round((len(ordered)-1)*fraction))]["id"]


class Mount:
    def __init__(self, url, config):
        self.url = url
        self.config = config
        self.path = f"/devices/telescope/{config.number}/"
        self.location = EarthLocation.from_geodetic(config.longitude*u.deg, config.latitude*u.deg, config.elevation*u.m)
        self.system = None

    async def read(self, member):
        return await local_indi.get(self.url, self.path+member)

    async def preflight(self):
        if await identity(self.url,"telescope",self.config.number) != self.config.identity:
            raise ValueError("The configured mount identity changed")
        if not await self.read("connected") or await self.read("atpark") or await self.read("slewing"):
            raise ValueError("Mount must be connected, unparked and stationary")
        if not await self.read("canslewasync"):
            raise ValueError("Mount must support asynchronous equatorial slews")
        self.system = await self.read("equatorialsystem")
        if self.system not in (1, 2):
            raise ValueError("Mount must report topocentric or J2000 coordinates")

    def to_driver(self, target, stamp):
        return target.icrs if self.system == 2 else target.transform_to(TETE(obstime=stamp, location=self.location))

    def from_driver(self, ra, dec, stamp):
        frame = "icrs" if self.system == 2 else TETE(obstime=stamp, location=self.location)
        return SkyCoord(ra*u.hourangle, dec*u.deg, frame=frame).icrs

    async def current(self):
        return await self.read("rightascension"), await self.read("declination")

    async def check_target_altitude(self,target):
        stamp,location = Time.now(),self.location
        source = "the app’s observing location and current time"
        try:
            data = await self.read("siteclock")
            updated = datetime.fromisoformat(data["utc"].replace("Z","+00:00"))
            reported = datetime.fromisoformat(data["sampled_at"])
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=timezone.utc)
            if reported.tzinfo is None:
                reported = reported.replace(tzinfo=timezone.utc)
            age = datetime.now(timezone.utc)-reported
            estimate = updated+max(timedelta(),age)
            if abs(estimate-datetime.now(timezone.utc))>timedelta(days=1):
                raise ValueError("Mount clock is stale")
            stamp = Time(estimate)
            location = EarthLocation.from_geodetic(data["longitude"]*u.deg,data["latitude"]*u.deg,data["elevation"]*u.m)
            source = "the mount’s location and time"
        except (local_indi.Unsupported,KeyError,TypeError,ValueError):
            pass
        altitude = target.transform_to(AltAz(obstime=stamp,location=location)).alt.deg
        if altitude<0:
            raise ValueError(f"The target is below the horizon ({altitude:.1f}° altitude) based on {source}.")
        minimum = self.config.minimum_altitude
        if minimum is not None and altitude<minimum:
            raise ValueError(f"The target is at {altitude:.1f}° altitude, below the configured {minimum:g}° minimum, based on {source}.")

    async def slew_driver(self, ra, dec, stop, *, correction_deg=None, expected_pier=None):
        stamp = Time.now()
        await require_idle_guider()
        ensure_not_cancelled(stop)
        restore_guide_rate = None
        try:
            try:
                controls = await self.read("motioncontrols")
            except (local_indi.Unsupported,KeyError):
                controls = {}
            rate = select_slew_rate(controls.get("slew_rates",[]),correction_deg)
            if rate:
                if rate in controls.get("guide_linked_slew_rates", []):
                    restore_guide_rate = controls.get("guide_rate")
                await local_indi.put(self.url,self.path+"manualrate",Rate=rate)
            ensure_not_cancelled(stop)
            await local_indi.put(self.url,self.path+"slewtocoordinatesasync",RightAscension=ra,Declination=dec)
            sent_at = time.monotonic()
            deadline = sent_at+120
            tolerance = min(30,self.config.pointing_tolerance_arcsec/2)
            expected = self.from_driver(ra,dec,stamp)
            settled_since = None
            while True:
                ensure_not_cancelled(stop)
                if expected_pier is not None:
                    pier = await self.read("sideofpier")
                    if pier in (0, 1) and pier != expected_pier:
                        raise ValueError("The mount reported the opposite pier side during the calibration slew. Slew aborted.")
                actual_ra, actual_dec = await self.current()
                actual = self.from_driver(actual_ra,actual_dec,stamp)
                separation = actual.separation(expected).arcsec
                moving = await self.read("slewing")
                elapsed = time.monotonic()-sent_at
                if elapsed >= .6 and not moving and separation <= tolerance:
                    break
                # Some drivers report positions coarsely (low-precision LX200,
                # backlash approach). Accept a stationary mount that is close,
                # and fail quickly instead of waiting for the deadline otherwise.
                settled_since = None if moving or elapsed < .6 else settled_since or time.monotonic()
                if settled_since is not None and time.monotonic()-settled_since >= 3:
                    if separation <= 360:
                        logging.getLogger(__name__).warning(
                            "Mount stopped %.0f arcsec from the commanded position; accepting coarse driver report",separation)
                        break
                    raise ValueError(f"The mount stopped {separation/60:.1f} arcmin away from the commanded position. "
                                     "Check the mount limits, park state and driver messages.")
                if time.monotonic()>deadline:
                    raise ValueError("Mount did not reach the requested pointing before the slew deadline")
                await asyncio.sleep(.3)
            await asyncio.sleep(2)
        except BaseException:
            try:
                await local_indi.put(self.url,self.path+"abortslew")
            except Exception as exc:
                logging.getLogger(__name__).error("Failed to abort mount slew: %s",exc)
            raise
        if restore_guide_rate is not None:
            await local_indi.put(self.url, self.path + "guiderate", Rate=restore_guide_rate)

    async def slew(self, target, stop, *, correction_deg=None, expected_pier=None):
        position = self.to_driver(target,Time.now())
        await self.slew_driver(position.ra.hour,position.dec.deg,stop,correction_deg=correction_deg,expected_pier=expected_pier)

    def key(self):
        return self.url, self.config.number

    async def belief(self):
        """Where the mount reports it is pointing, as an ICRS direction."""
        position = self.from_driver(*await self.current(), Time.now())
        return SkyCoord(position.ra, position.dec, frame="icrs")

    async def verified_belief(self):
        believed = await self.belief()
        verified = VERIFIED_POINTINGS.get(self.config.identity)
        if verified and time.monotonic()-verified[2] < 8*3600:
            reported, measured, _ = verified
            # Reuse an optical measurement only while the mount still reports
            # the same field. A later slew requires a fresh verification.
            if reported.separation(believed).arcsec < 60:
                return measured
        return believed

    async def sync(self, actual):
        """Tell the mount that it is really pointing at ``actual``.

        Uses INDI sync so the driver's own pointing model improves. When the
        driver has no sync, the measured error is kept as an app-side offset
        applied to later solar-system GoTos. Returns the method used."""
        believed = await self.belief()
        east, north = believed.spherical_offsets_to(actual)
        try:
            position = self.to_driver(actual, Time.now())
            await local_indi.put(self.url, self.path+"synctocoordinates",
                                 RightAscension=position.ra.hour, Declination=position.dec.deg)
            POINTING_OFFSETS.pop(self.key(), None)
            return "mount sync"
        except local_indi.Unsupported:
            # The belief is the mount's raw report, so this is the full error,
            # not a residual on top of an earlier offset.
            POINTING_OFFSETS[self.key()] = (east.arcsec, north.arcsec, time.monotonic())
            return "app pointing offset (driver has no sync)"

    def corrected(self, target):
        """Apply an app-side pointing offset learned when the driver cannot sync."""
        offset = POINTING_OFFSETS.get(self.key())
        if not offset or time.monotonic()-offset[2] > 8*3600:
            return target
        # The mount lands at commanded+offset, so command target-offset.
        return target.spherical_offsets_by(-offset[0]*u.arcsec, -offset[1]*u.arcsec)


# Measured (east, north) arcsec between where an unsyncable mount reports and
# where it really points, keyed by (server URL, mount number).
POINTING_OFFSETS = {}
VERIFIED_POINTINGS = {}

async def narrowband_settings(camera, defaults, seconds, gain):
    if not defaults.narrowband:
        return seconds, gain
    maximum_exposure = await camera.read("exposuremax")
    seconds = min(maximum_exposure, 120, max(seconds, defaults.narrowband_exposure))
    current = await camera.read("gain", optional=True)
    limits = await camera.read("gainlimits", optional=True)
    if current is not None and limits:
        low, high = limits
        preferred = defaults.narrowband_gain
        if preferred is None:
            preferred = round(low + .75 * (high - low))
        gain = round(min(high, max(low, gain if gain is not None else max(current,preferred))))
    return seconds, gain


async def active_solve_configuration(url):
    from .profiles import active_profile
    from types import SimpleNamespace
    profile=active_profile() or {}
    slot=profile.get("slots",{}).get("efw")
    filters={int(key):SolveFilter.model_validate(value) for key,value in profile.get("centering",{}).get("filters",{}).items()}
    return await solve_configuration(SimpleNamespace(url=url),SimpleNamespace(config=SimpleNamespace(solve_filterwheel=slot,solve_filters=filters)))


async def solve_configuration(camera, mount, use_filter=True):
    defaults = solve_defaults()
    preset = None
    if use_filter and mount.config.solve_filterwheel:
        path = f"/devices/filterwheel/{mount.config.solve_filterwheel}/"
        if await local_indi.get(camera.url, path+"connected"):
            deadline = time.monotonic()+30
            while (slot := await local_indi.get(camera.url,path+"position")) < 0:
                if time.monotonic() >= deadline:
                    raise ValueError("The filter wheel did not reach a slot before centering")
                await asyncio.sleep(.2)
            preset = mount.config.solve_filters.get(slot, SolveFilter())
            defaults = defaults.model_copy(update={"narrowband":preset.narrowband})
    return defaults, preset


async def probe(camera, mount, seconds, stop, update, *, use_filter=False, solve_options=None, exposure_multiplier=1, minimum_stars=0):
    import tempfile
    from pathlib import Path

    from .astronomy import Solve, solve_path
    from .images import write_fits_atomic

    ensure_not_cancelled(stop)
    original_seconds = seconds
    defaults, preset = await solve_configuration(camera, mount)
    gain = None
    if use_filter or preset is not None:
        seconds, gain = defaults.exposure, defaults.gain
    if defaults.narrowband:
        seconds = defaults.narrowband_exposure
        gain = defaults.narrowband_gain
        seconds, gain = await narrowband_settings(camera, defaults, seconds, gain)
    if preset:
        seconds = preset.exposure if preset.exposure is not None else seconds
        gain = preset.gain if preset.gain is not None else gain
    minimum, maximum = await camera.read("exposuremin"), await camera.read("exposuremax")
    if exposure_multiplier != 1:
        seconds = min(maximum, 120, seconds * exposure_multiplier)
    if not minimum <= seconds <= maximum:
        raise ValueError(f"Probe exposure must be between {minimum} and {maximum} seconds")
    width,height = await camera.read("numx"),await camera.read("numy")
    max_adu = await camera.read("maxadu")
    if not 0<width*height<=80_000_000:
        raise ValueError("Camera image exceeds the supported size")
    if await camera.read("camerastate") != 0:
        raise ValueError("Camera is busy before the solve exposure")
    can_abort = await camera.read("canabortexposure",optional=True) is True
    captured_at = Time.now().utc.to_datetime(timezone=timezone.utc)
    update("EXPOSING",f"{'Narrowband' if defaults.narrowband else 'Broadband'} solve exposure: {seconds:g}s, gain {gain if gain is not None else 'current'}",ends=time.time()+seconds)
    previous_gain = await camera.read("gain") if gain is not None else None
    if gain is not None and previous_gain is None:
        raise ValueError("The camera did not report its current gain for centering")
    issued = False
    try:
        if gain is not None and gain != previous_gain:
            await camera.write("gain", Gain=gain)
        issued = True
        await camera.write("startexposure",Duration=seconds,Light=True)
        deadline = time.monotonic()+seconds+90
        while not await camera.read("imageready"):
            ensure_not_cancelled(stop)
            if time.monotonic()>=deadline or await camera.read("camerastate")==5:
                raise ValueError("Camera failed to deliver the plate solve exposure")
            await asyncio.sleep(.25)
        ensure_not_cancelled(stop)
        update("DOWNLOADING")
        pixels = await local_indi.camera_image(camera.url,camera.base+"imagearray",width,height,max_adu)
    except BaseException:
        if issued and can_abort:
            try:
                await camera.write("abortexposure")
                deadline = time.monotonic() + 8
                while await camera.read("camerastate") == 2 and time.monotonic() < deadline:
                    await asyncio.sleep(.1)
            except Exception as exc:
                logging.getLogger(__name__).error("Failed to abort solve exposure: %s",exc)
        raise
    finally:
        if gain is not None and gain != previous_gain:
            await camera.write("gain", Gain=previous_gain)
    with tempfile.TemporaryDirectory(prefix="astroapp-probe-") as directory:
        frame = Path(directory)/"probe.fits"
        if pixels.ndim == 3:
            pixels = pixels.astype("float32").mean(axis=-1)
        if minimum_stars:
            from .guide_measurements import guide_stars
            # A moving planet cannot supply a catalog quad. Catch genuinely
            # star-poor fields before spending the full solver timeout.
            stars = await asyncio.to_thread(guide_stars,pixels,max_adu,snr_min=4,
                                            hfd_min=.7,hfd_max=18,aperture=9,limit=30)
            if len(stars)<minimum_stars:
                raise HTTPException(422,f"Only {len(stars)} usable star-like sources detected in the {seconds:g}s plate-solve exposure")
        metadata = {}
        if defaults.narrowband and await camera.read("binx", optional=True) == 1 and await camera.read("biny", optional=True) == 1:
            pattern = await camera.read("cfapattern", optional=True)
            if pattern:
                metadata["BAYERPAT"] = pattern
        await asyncio.to_thread(write_fits_atomic,frame,pixels,metadata)
        update("PLATE_SOLVING", "Searching local star indexes")
        options = dict(solve_options or {})
        if defaults.narrowband:
            options["narrowband"] = True
            options["downsample"] = 1
            options["timeout"] = options.get("timeout", 60)
        solving = asyncio.create_task(solve_path(frame,Solve(job="probe",sequence=1,**options)))
        try:
            while not solving.done():
                ensure_not_cancelled(stop)
                await asyncio.wait({solving},timeout=.25)
            calculated = await solving
        finally:
            if not solving.done():
                solving.cancel()
                await asyncio.gather(solving,return_exceptions=True)
    return calculated,captured_at + timedelta(seconds=(seconds-original_seconds)/2)


async def center(camera, mount, target, stop, update, *, already_pointed=False, reframe=False, meridian_options=None):
    from .acquisition import prepare_filter
    wheel, slot = mount.config.solve_filterwheel, mount.config.solve_filter_slot
    original = None
    try:
        if wheel is not None and slot is not None:
            original, _, _ = await prepare_filter(camera.url, wheel, None, stop)
            if original != slot:
                update("PREPARING", f"Selecting plate-solving filter slot {slot+1}")
                await prepare_filter(camera.url, wheel, slot, stop)
        return await center_with_filter(camera, mount, target, stop, update, already_pointed=already_pointed,
                                        reframe=reframe, meridian_options=meridian_options)
    finally:
        if original is not None and original != slot:
            update("PREPARING", f"Restoring imaging filter slot {original+1}")
            restore_stop = asyncio.Event()
            await prepare_filter(camera.url, wheel, None, restore_stop)
            await prepare_filter(camera.url, wheel, original, restore_stop)


async def center_with_filter(camera, mount, target, stop, update, *, already_pointed=False, reframe=False, meridian_options=None):
    from .acquisition import telescope_metadata
    from .astronomy import Coordinates

    pointing = target.sky()
    focal_length = mount.config.solve_focal_mm or telescope_metadata(mount.config.telescope_id, mount.config.optical_multiplier).get("FOCALLEN")
    scale = None
    if focal_length:
        pitch = await camera.read("pixelsizex", optional=True)
        binning = await camera.read("binx", optional=True)
        if pitch and binning:
            scale = 206.265 * pitch * binning / focal_length
    options = {"coordinates": Coordinates(ra=target.ra, dec=target.dec), "radius": 8, "timeout": 35}
    width, height = await camera.read("numx"), await camera.read("numy")
    if scale is not None and 0 < scale <= 120:
        options["scale"] = scale
    # Small images and tight fields benefit from preserving faint, compact sources.
    if min(width, height) <= 1600 or (scale and min(width, height) * scale < 1800):
        options["downsample"] = 1
    correction = pointing
    correction_deg = None
    defaults, _ = await solve_configuration(camera, mount)
    retries = defaults.narrowband_retries if defaults.narrowband else defaults.retries
    needs_slew = not (already_pointed or reframe)
    pier = None
    if meridian_options:
        from .meridian import guard_centering, meridian_pier_side
        if already_pointed:
            pier = await meridian_pier_side(mount, meridian_options)
    adjustment_budget = 3.0
    for attempt in range(retries+1):
        update("PREPARING", f"Centering attempt {attempt+1}/{retries+1}")
        if needs_slew:
            if meridian_options and correction_deg is not None:
                await guard_centering(mount, pointing, correction, pier)
            if meridian_options:
                logging.getLogger(__name__).info("Plan centering slew %d: RA %.6f Dec %.6f, correction %s deg, pier %s",
                                                 attempt+1, correction.ra.deg, correction.dec.deg, correction_deg, pier)
            update("SLEWING")
            await mount.slew(correction,stop,**({"correction_deg":correction_deg} if correction_deg is not None else {}))
            if meridian_options:
                if correction_deg is None:
                    pier = await meridian_pier_side(mount, meridian_options)
                else:
                    await guard_centering(mount, pointing, None, pier)
        try:
            solved, _ = await probe(camera, mount, mount.config.solve_exposure, stop, update,
                                    use_filter=True, solve_options=options if attempt==0 else {**options,"downsample":1,"timeout":60 if defaults.narrowband else 85,"radius":min(90,8+attempt*12)},
                                    exposure_multiplier=1 if attempt==0 else min(3,1+attempt*.5))
        except HTTPException as exc:
            if exc.status_code not in (422,504):
                raise
            ensure_not_cancelled(stop)
            if attempt==retries:
                raise ValueError("Could not solve the centering exposures. Verify filter, gain, exposure, focus and installed indexes.") from exc
            needs_slew = False
            update("PREPARING",f"Retrying plate solving ({attempt+1}/{retries})")
            continue
        needs_slew = True
        measured = Coordinates(ra=solved["ra_icrs_deg"],dec=solved["dec_icrs_deg"]).sky()
        error = measured.separation(pointing).arcsec
        update("PREPARING", f"Plate solved. Pointing error: {error:.1f} arcseconds")
        if error <= mount.config.pointing_tolerance_arcsec:
            if isinstance(mount, Mount):
                VERIFIED_POINTINGS[mount.config.identity] = (await mount.belief(), measured, time.monotonic())
            return
        angle = measured.position_angle(pointing)
        distance = measured.separation(pointing)
        correction_deg = distance.deg
        if reframe:
            if correction_deg > adjustment_budget:
                raise ValueError("Recenter requires a larger move than a framing adjustment. Use GoTo and center for a distant target.")
            adjustment_budget -= correction_deg
            correction = (await mount.belief()).directional_offset_by(angle,distance)
            await mount.check_target_altitude(correction)
        else:
            correction = correction.directional_offset_by(angle,distance)
    raise ValueError("Centering failed to reach the configured pointing tolerance within the configured retry limit")


async def polar(camera, mount, options, stop, update):
    from .polar_refinement import solved_pose
    from .astronomy import PolarAlignment, PolarSample, polar_alignment

    samples=[]
    ra,dec=await mount.current()
    for index in range(3):
        if index:
            update("SLEWING")
            await mount.slew_driver((ra+index*options.direction*options.degrees/15)%24,dec,stop)
        result,stamp=await probe(camera,mount,mount.config.solve_exposure,stop,update)
        stamp+=timedelta(seconds=mount.config.solve_exposure/2)
        samples.append(PolarSample(ra=result["ra_icrs_deg"],dec=result["dec_icrs_deg"],observed_at=stamp))
    baseline = await asyncio.to_thread(polar_alignment,PolarAlignment(
        latitude=mount.config.latitude,longitude=mount.config.longitude,elevation=mount.config.elevation,samples=samples))
    return {**baseline,"latitude":mount.config.latitude,"longitude":mount.config.longitude,
            "elevation":mount.config.elevation,"reference":solved_pose(result,stamp)}
