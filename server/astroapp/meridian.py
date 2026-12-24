"""Per-panel automatic meridian flip timing and execution."""
import asyncio
import logging
import time

import astropy.units as u
from astropy.coordinates import TETE
from astropy.time import Time
from pydantic import BaseModel, Field, model_validator

from . import local_indi, mount_workflows as motion


class MeridianFlip(BaseModel):
    minutes_after: float = Field(default=5, ge=0, le=120)
    max_minutes_after: float = Field(default=10, ge=0, le=120)
    pause_before: float = Field(default=0, ge=0, le=120)
    settle_seconds: float = Field(default=10, ge=0, le=300)
    use_pier_side: bool = True
    recenter: bool = True
    rotate_preview: bool = False

    @model_validator(mode="after")
    def check_window(self):
        if self.max_minutes_after < self.minutes_after:
            raise ValueError("Maximum minutes after meridian must be at least minutes after meridian")
        return self


def flip_due(minutes, seconds, options):
    if minutes >= options.minutes_after:
        return True
    latest = -options.pause_before if options.pause_before else options.max_minutes_after
    return minutes + seconds * 1.0027379 / 60 > latest


class PointingMismatch(ValueError):
    pass


async def imaging_pointing(mount, planned, center_enabled, *, acknowledged=False):
    """Confirm that a manual imaging plan describes the field being tracked."""
    if center_enabled or acknowledged:
        return planned
    actual = await mount.verified_belief() if hasattr(mount, "verified_belief") else await mount.belief()
    distance = actual.separation(planned.sky()).arcsec
    tolerance = mount.config.pointing_tolerance_arcsec
    if distance > tolerance:
        raise PointingMismatch(
            f"Plan pointing mismatch. Planned RA {planned.ra:.5f}°, Dec {planned.dec:.5f}°; "
            f"mount RA {actual.ra.deg:.5f}°, Dec {actual.dec.deg:.5f}°. "
            f"The fields differ by {distance/60:.2f} arcminutes. "
            "Update the plan in Framing and Mosaic or enable GoTo and Center before starting."
        )
    return planned


def minutes_from_meridian(target, location):
    stamp = Time.now()
    apparent = target.transform_to(TETE(obstime=stamp, location=location))
    lst = stamp.sidereal_time("apparent", longitude=location.lon)
    return (lst - apparent.ra).wrap_at(12*u.hourangle).hour * 60


async def wait(seconds, stop):
    motion.ensure_not_cancelled(stop)
    try:
        await asyncio.wait_for(stop.wait(), seconds)
    except TimeoutError:
        return
    motion.ensure_not_cancelled(stop)


async def stop_guider(stop):
    from .guiding import guider
    restart = guider.alive and guider.mode == "Guiding"
    await guider.stop_capture()
    motion.ensure_not_cancelled(stop)
    return restart


async def restart_guider(stop, profile=None):
    from .guiding import guider
    ident, settings = profile or (guider.ident, guider.profile)
    if settings is None:
        raise ValueError("Save a guiding profile before starting")
    try:
        # Configuration reads the persistent calibration for this profile.
        # A missing calibration is an explicit user action, never a slew
        # or calibration initiated by a sequence.
        await guider.configure(ident, settings, "Guiding")
        await guider.settle(stop)
    except Exception:
        await guider.stop_capture()
        raise


async def wait_for_transit(mount, sky, options, stop, update, progress=None):
    update("MERIDIAN_FLIP", "Tracking paused until the flip window")
    tracking = await mount.read("tracking")
    if tracking:
        await local_indi.put(mount.url, mount.path+"tracking", Tracking=False)
    while (remaining := options.minutes_after - minutes_from_meridian(sky, mount.location)) > 0:
        if progress:
            progress("waiting", time.time()+remaining*60/1.0027379)
        await wait(min(5, remaining * 60 / 1.0027379), stop)
    motion.ensure_not_cancelled(stop)
    if tracking:
        await local_indi.put(mount.url, mount.path+"tracking", Tracking=True)


async def wait_before_initial_pointing(mount, pointing, options, stop, update, progress=None):
    if not options.pause_before:
        return
    sky = pointing.sky()
    if -options.pause_before <= minutes_from_meridian(sky, mount.location) < options.minutes_after:
        await wait_for_transit(mount, sky, options, stop, update, progress)


async def meridian_pier_side(mount, options):
    try:
        side = await mount.read("sideofpier")
    except local_indi.Unsupported:
        side = -1
    if side in (0, 1):
        return side
    if options.use_pier_side:
        raise ValueError("The mount has not reported its pier side for the meridian flip")
    return None


async def guard_centering(mount, target, correction, pier):
    """A GoTo correction can trigger a second flip even for a small offset."""
    if pier is not None and await mount.read("sideofpier") != pier:
        raise ValueError("Pier side changed during centering. Stopped before another GoTo.")
    if correction is None:
        return
    target_minutes = minutes_from_meridian(target, mount.location)
    command_minutes = minutes_from_meridian(correction, mount.location)
    if (target_minutes >= 0) != (command_minutes >= 0):
        raise ValueError("Centering correction crosses the meridian. Stopped to prevent a reverse flip.")
    if pier is not None and pier != (0 if command_minutes >= 0 else 1):
        raise ValueError("Centering correction would request the opposite pier side. Stopped before another GoTo.")


async def flip_if_due(camera, mount, pointing, seconds, options, stop, update, progress=None):
    sky = pointing.sky()
    minutes = minutes_from_meridian(sky, mount.location)
    if not flip_due(minutes, seconds, options):
        return False
    before = await meridian_pier_side(mount, options)
    if before == 0:
        # Already on the post-transit pier side. A time-only policy must not
        # issue another GoTo when the hardware confirms a flip is unnecessary.
        return False
    if not await mount.read("tracking"):
        raise ValueError("The mount is no longer tracking at the meridian flip")
    motion.ensure_not_cancelled(stop)
    if progress:
        progress("flipping")
    update("MERIDIAN_FLIP", "Preparing to flip")
    resume_guiding = await stop_guider(stop)
    if minutes_from_meridian(sky, mount.location) < options.minutes_after:
        await wait_for_transit(mount, sky, options, stop, update, progress)
    if progress:
        progress("flipping")
    update("MERIDIAN_FLIP", "Slewing to the target on the opposite side")
    logging.getLogger(__name__).info("Meridian flip: slewing from pier %s to the target after transit", before)
    await mount.slew(sky, stop)
    await wait(options.settle_seconds, stop)
    if before is not None and await mount.read("sideofpier") != 0:
        raise ValueError("The mount did not report a change of pier side after the flip")
    if options.recenter:
        update("MERIDIAN_FLIP", "Recentering after the flip")
        def recenter_progress(state, detail=None, ends=None):
            update("MERIDIAN_FLIP", detail or "Recentering after the flip", ends)
        await motion.center(camera, mount, pointing, stop, recenter_progress, already_pointed=True,
                            meridian_options=options)
        if before is not None and await mount.read("sideofpier") != 0:
            raise ValueError("The mount changed back to the previous pier side during recentering")
    if resume_guiding:
        update("MERIDIAN_FLIP", "Waiting for guiding to settle")
        await restart_guider(stop)
    return True
