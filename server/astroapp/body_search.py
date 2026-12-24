"""Find and center the Moon, Sun and planets when the mount's GoTo misses.

An unsynced mount commonly lands a few degrees from the commanded position.
At planetary focal lengths that is dozens of fields of view away, and a
plate solve at the target is usually impossible (tiny field, bright disk, or
daylight). This module:

1. looks for the target in the GoTo field;
2. if the field is wide enough and it is night, plate-solves the field,
   syncs the mount and repeats the GoTo;
3. otherwise searches a square spiral of fields around the ephemeris;
4. for the Moon and Sun, walks from inside the disk out to the limb;
5. centers with the calibrated visual routine and syncs the mount on the
   body so later GoTos land close.
"""
import logging
import math
import shutil
import time
from contextlib import suppress

import astropy.units as u
import numpy as np
from astropy.coordinates import AltAz, SkyCoord, get_sun
from astropy.time import Time
from fastapi import HTTPException

from . import acquisition as acq, local_indi as indi, mount_workflows as motion
from .video_tracking import TargetLost, centroid, disk_presence, full_scale, limb_distance, luminance

logger = logging.getLogger("uvicorn.error")

MAX_SEARCH_FIELDS = 220
MIN_SOLVABLE_FIELD_ARCMIN = 8


def search_offsets(step, radius, limit=MAX_SEARCH_FIELDS):
    """(east, north) arcsec offsets on a square spiral, inner rings first.

    Points inside one ring follow the perimeter so consecutive moves are a
    single step apart."""
    offsets = []
    if step <= 0:
        return offsets
    for ring in range(1, int(math.ceil(radius/step))+1):
        points = [(i*step, j*step) for i in range(-ring, ring+1) for j in range(-ring, ring+1)
                  if max(abs(i), abs(j)) == ring]
        points.sort(key=lambda point: math.atan2(point[1], point[0]))
        for point in points:
            offsets.append(point)
            if len(offsets) >= limit:
                return offsets
    return offsets


def search_step(planet, field_arcsec, radius_arcsec):
    """Grid spacing that leaves no gaps for the kind of target."""
    if planet:
        # The planet itself must fall inside one field.
        return .65*field_arcsec
    # Any part of a large disk (limb, inside, partial) in the frame counts.
    return .95*(radius_arcsec + field_arcsec/2)


def night_at(location, stamp=None):
    with suppress(Exception):
        sun = get_sun(stamp or Time.now()).transform_to(AltAz(obstime=stamp or Time.now(), location=location))
        return sun.alt.deg < -6
    return False


class BodyLocator:
    def __init__(self, controller, body, mount, stop, radius_px, details, progress=None):
        self.controller = controller
        self.body = body
        self.mount = mount
        self.stop = stop
        self.radius = radius_px
        self.details = details
        self.progress = progress or (lambda message: None)
        self.planet = body.mode == "planetary"
        self.scale = 206.265*controller.pitch/body.focal_length
        self.field = min(controller.width, controller.height)*self.scale
        self.radius_arcsec = (radius_px or 0)*self.scale
        self.sky_level = None
        self.pending = None
        self.bits = None
        with suppress(Exception):
            self.bits = int(indi.number(controller.device, "CCD_INFO", "CCD_BITSPERPIXEL"))

    def settings(self):
        return self.body.model_copy(update={"roi": None, "track_roi": False})

    async def start(self):
        _, first = await self.controller.first_frame(self.settings(), allow_snapshot=True)
        self.pending = first

    async def frame_after(self, after_ns):
        if self.pending is not None and after_ns is None:
            frame, self.pending = self.pending[0], None
            return frame
        self.pending = None
        if self.controller.snapshotting:
            return (await self.controller.snapshot(timeout=self.controller.snapshot_exposure+12))[0]
        # Skip frames that were exposing while the mount was still moving.
        settle = after_ns + int(self.body.exposure_ms*1e6) + 80_000_000
        deadline = time.monotonic()+12+self.body.exposure_ms/1000
        while time.monotonic() < deadline:
            motion.ensure_not_cancelled(self.stop)
            frame, stamp = await self.controller.frame(self.body.bit_depth)
            if stamp >= settle:
                return frame
        raise ValueError("No fresh camera frame arrived after the mount moved")

    async def look(self, after_ns=None):
        """Return a sighting (kind, value) in the current field, or None."""
        import asyncio
        from . import video

        frame = await self.frame_after(after_ns)
        motion.ensure_not_cancelled(self.stop)
        with suppress(Exception):
            await video.publish_pointing_preview(frame, self.controller, self.body)
        image = await asyncio.to_thread(lambda: luminance(frame).astype(np.float32))
        if self.planet:
            try:
                return "planet", await asyncio.to_thread(centroid, image, self.radius)
            except TargetLost:
                return None
        kind, value = await asyncio.to_thread(disk_presence, image, self.radius or 0,
                                              full_scale(frame, self.bits), self.sky_level)
        if kind == "sky":
            self.sky_level = value if self.sky_level is None else min(self.sky_level, value)
            return None
        return kind, value

    async def move_to(self, goal):
        here = await self.mount.belief()
        await self.mount.check_target_altitude(goal)
        await self.mount.slew(goal, self.stop, correction_deg=max(.01, here.separation(goal).deg))
        return time.time_ns()

    def can_solve(self):
        return (self.body.target != "sun" and self.field >= MIN_SOLVABLE_FIELD_ARCMIN*60
                and shutil.which("solve-field") is not None and night_at(self.mount.location))

    async def solve_and_sync(self):
        """Plate-solve the current (star) field and sync the mount to it."""
        from .astronomy import Coordinates

        self.progress("Plate solving the GoTo field to measure the mount's pointing error")
        await self.controller.stop()
        try:
            camera = acq.Camera(self.controller.url, self.body.camera)
            if "HOR_BIN" in indi.writable_vector(self.controller.device, "CCD_BINNING"):
                await self.controller.update("CCD_BINNING", {"HOR_BIN": 1, "VER_BIN": 1})
            await self.controller.update("CCD_FRAME", self.controller.sensor.values())
            believed = await self.mount.belief()
            minimum = await camera.read("exposuremin")
            maximum = await camera.read("exposuremax")
            for seconds, timeout in ((2, 45), (6, 90)):
                motion.ensure_not_cancelled(self.stop)
                options = {"timeout": timeout, "radius": 25, "scale": self.scale,
                           "downsample": 2 if min(self.controller.width, self.controller.height) >= 1600 else 1,
                           "coordinates": Coordinates(ra=believed.ra.deg, dec=believed.dec.deg)}
                try:
                    solution, _ = await motion.probe(camera, self.mount, min(maximum, max(minimum, seconds)), self.stop,
                                                     lambda *args, **kwargs: None, solve_options=options, minimum_stars=6)
                except HTTPException as exc:
                    if exc.status_code not in (422, 504):
                        raise
                    logger.info("%s pointing solve at %ss failed: %s", self.body.target, seconds, exc.detail)
                    continue
                actual = SkyCoord(solution["ra_icrs_deg"]*u.deg, solution["dec_icrs_deg"]*u.deg, frame="icrs")
                error = believed.separation(actual)
                method = await self.mount.sync(actual)
                logger.info("%s GoTo field solved %.2f° from the mount position; %s", self.body.target, error.deg, method)
                self.details["pointing_error_arcmin"] = round(error.arcmin, 1)
                self.details["pointing_correction"] = f"plate solve, {method}"
                return True
            return False
        finally:
            await self.controller.stop()
            await self.start()

    async def search(self, origin):
        step = search_step(self.planet, self.field, self.radius_arcsec)
        radius = self.body.search_radius*3600
        offsets = search_offsets(step, radius)
        if not offsets:
            return None
        reach = max(math.hypot(*point) for point in offsets)
        logger.info("%s search: %d fields, step %.1f arcmin, reach %.2f°",
                    self.body.target, len(offsets), step/60, reach/3600)
        for index, (east, north) in enumerate(offsets, 1):
            motion.ensure_not_cancelled(self.stop)
            self.progress(f"Searching for {self.body.target.title()}: field {index} of {len(offsets)} "
                          f"({math.hypot(east, north)/60:.0f} arcmin from the ephemeris)")
            goal = origin.spherical_offsets_by(east*u.arcsec, north*u.arcsec)
            try:
                after = await self.move_to(goal)
            except ValueError as exc:
                if "horizon" in str(exc) or "altitude" in str(exc):
                    continue
                raise
            hit = await self.look(after)
            if hit:
                self.details["search_fields"] = index
                return hit
        self.details["search_reach_deg"] = round(reach/3600, 2)
        return None

    def centrality(self, point):
        """0 at the frame edge, 1 at the center."""
        x, y = point
        half_w, half_h = (self.controller.width-1)/2, (self.controller.height-1)/2
        return max(0., min(1-abs(x-half_w)/half_w, 1-abs(y-half_h)/half_h))

    async def bring_inward(self, hit):
        """Move a planet found near a field edge toward the center.

        The camera orientation is unknown before calibration, so try short
        moves in several directions and keep the one that centers it best."""
        if not self.planet or self.centrality(hit[1]) >= .45:
            return hit
        best_score, best_goal, best_hit = self.centrality(hit[1]), await self.mount.belief(), hit
        for _ in range(2):
            origin = best_goal
            for angle in range(0, 360, 45):
                motion.ensure_not_cancelled(self.stop)
                goal = origin.directional_offset_by(angle*u.deg, .3*self.field*u.arcsec)
                found = await self.look(await self.move_to(goal))
                if found and self.centrality(found[1]) > best_score:
                    best_score, best_goal, best_hit = self.centrality(found[1]), goal, found
            if best_score >= .45:
                break
        found = await self.look(await self.move_to(best_goal))
        return found or best_hit

    def large_disk(self):
        return not self.planet and (self.radius or 0) > .9*min(self.controller.width, self.controller.height)

    async def radial_distance(self, after_ns):
        """Arcsec from the current pointing to the disk center, or the sighting kind."""
        import asyncio

        frame = await self.frame_after(after_ns)
        image = await asyncio.to_thread(lambda: luminance(frame).astype(np.float32))
        try:
            pixels = await asyncio.to_thread(limb_distance, image, self.radius)
            return self.radius_arcsec + pixels*self.scale
        except TargetLost:
            kind, value = await asyncio.to_thread(disk_presence, image, self.radius,
                                                  full_scale(frame, self.bits), self.sky_level)
            return kind

    async def limb_sample(self, origin, east, north, outward):
        """Measure the radial distance near (east, north), stepping along
        ``outward`` (unit east/north) until the limb is in view."""
        step = .4*self.field
        for attempt in range(6):
            goal = origin.spherical_offsets_by(east*u.arcsec, north*u.arcsec)
            result = await self.radial_distance(await self.move_to(goal))
            if not isinstance(result, str):
                return np.array([east, north]), result
            direction = 1 if result == "inside" else -1 if result == "sky" else 0
            if direction == 0:
                direction = 1 if attempt % 2 == 0 else -1
            east += direction*step*outward[0]
            north += direction*step*outward[1]
        return None

    async def trilaterate(self):
        """Center a disk much larger than the field from several limb distances."""
        from scipy import optimize

        origin = await self.mount.belief()
        first = await self.radial_distance(await self.move_to(origin))
        if isinstance(first, str):
            raise ValueError("The limb left the field before the disk center could be measured")
        samples = [(np.zeros(2), first)]
        delta = .2*self.field
        # The change of the limb distance with small moves points away from
        # the disk center, independent of camera orientation.
        gradient = []
        for east, north in ((delta, 0), (0, delta)):
            for sign in (1, -1):
                found = await self.radial_distance(await self.move_to(
                    origin.spherical_offsets_by(sign*east*u.arcsec, sign*north*u.arcsec)))
                if not isinstance(found, str):
                    samples.append((np.array([sign*east, sign*north]), found))
                    gradient.append(sign*(found-first)/delta)
                    break
            else:
                raise ValueError("The limb could not be followed while measuring its direction")
        outward = np.array(gradient)
        if np.linalg.norm(outward) < .3:
            raise ValueError("The limb distance did not change with mount motion. Check the focal length")
        outward /= np.linalg.norm(outward)
        center = -first*outward
        # Limb points spread around the disk constrain the center tangentially.
        for turn in (70, -70, 140, -140):
            angle = math.radians(turn)
            rotation = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
            direction = rotation @ outward
            point = center + direction*self.radius_arcsec
            self.progress(f"Measuring the {self.body.target.title()} limb at {turn:+d}°")
            found = await self.limb_sample(origin, point[0], point[1], direction)
            if found:
                samples.append(found)
                positions = np.array([item[0] for item in samples])
                distances = np.array([item[1] for item in samples])
                center = optimize.least_squares(lambda c: np.linalg.norm(positions-c, axis=1)-distances,
                                                center, loss="soft_l1", f_scale=3*self.scale).x
        positions = np.array([item[0] for item in samples])
        distances = np.array([item[1] for item in samples])
        angles = np.sort(np.arctan2((positions-center)[:, 1], (positions-center)[:, 0]))
        coverage = 2*math.pi-float(np.max(np.diff(np.r_[angles, angles[0]+2*math.pi])))
        if len(samples) < 5 or math.degrees(coverage) < 90:
            raise ValueError("Not enough of the limb could be measured to locate the disk center")
        residual = float(np.sqrt(np.mean((np.linalg.norm(positions-center, axis=1)-distances)**2)))
        await self.move_to(origin.spherical_offsets_by(center[0]*u.arcsec, center[1]*u.arcsec))
        self.details["centering_method"] = f"limb trilateration from {len(samples)} limb measurements (disk larger than field)"
        self.details["estimated_center"] = True
        return residual/self.scale

    async def walk_to_limb(self):
        """From inside a disk larger than the field, step outward to its limb."""
        start = await self.mount.belief()
        step = .5*self.field
        steps = max(2, math.ceil(2.4*max(self.radius_arcsec, self.field)/step))
        for angle in (0, 90, 180, 270, 45, 135, 225, 315):
            for index in range(1, steps+1):
                motion.ensure_not_cancelled(self.stop)
                self.progress(f"Inside the {self.body.target.title()} disk: stepping toward the limb")
                after = await self.move_to(start.directional_offset_by(angle*u.deg, index*step*u.arcsec))
                hit = await self.look(after)
                if hit is None:
                    break
                if hit[0] == "limb":
                    return hit
        await self.move_to(start)
        return None

    async def resolve(self, hit):
        """Turn any sighting of a disk into a fitted limb in the current field."""
        if hit[0] in ("limb", "planet"):
            return hit
        if hit[0] == "inside":
            return await self.walk_to_limb()
        here = await self.mount.belief()
        for angle in range(0, 360, 45):
            after = await self.move_to(here.directional_offset_by(angle*u.deg, .5*self.field*u.arcsec))
            found = await self.look(after)
            if found and found[0] == "limb":
                return found
            if found and found[0] == "inside":
                return await self.walk_to_limb()
        await self.move_to(here)
        return None


async def assist_with_finder(body, mount, stop, details, progress):
    """Use an aligned wide-field camera, then let the main sensor verify."""
    from . import video
    if not getattr(body,"guide_camera",None) or body.mode=="solar":
        return False
    finder_settings=body.model_copy(update={"camera":body.guide_camera,"focal_length":body.guide_focal_length,
        "gain":None,"exposure_ms":body.guide_exposure_ms,"roi":None,"track_roi":False,"feature_x":None,"feature_y":None})
    try:
        async with video.reserve_camera(acq.server_url(body.server),body.guide_camera):
            finder=video.CameraROIController(body.server,body.guide_camera)
            _,distance=video.topocentric(body.target,mount.location,Time.now())
            radius=video.apparent_radius(body.target,distance,finder.pitch,body.guide_focal_length)
            locator=BodyLocator(finder,finder_settings,mount,stop,radius,{},progress)
            try:
                if progress:
                    progress("Checking the aligned guide camera for the target")
                await locator.start()
                hit=await locator.look()
                if hit is None:
                    return False
            finally:
                await finder.stop()
            await video.SolarSystemAutoCenter.center(finder,finder_settings,mount,radius,stop)
            details["finder_assist"] = True
            return True
    except (ValueError,OSError) as exc:
        motion.ensure_not_cancelled(stop)
        logger.info("Finder assist did not center %s: %s",body.target,exc)
        return False


async def locate_and_center(controller, body, mount, stop, details, progress=None):
    """GoTo has already been sent. Find, center and sync on the body."""
    from . import video

    sky, distance = video.topocentric(body.target, mount.location, Time.now())
    radius = video.apparent_radius(body.target, distance, controller.pitch, body.focal_length)
    locator = BodyLocator(controller, body, mount, stop, radius, details, progress)
    name = body.target.title()
    try:
        await locator.start()
        hit = await locator.look()
        if hit is None and await assist_with_finder(body,mount,stop,details,progress):
            hit = await locator.look(time.time_ns())
        if hit is None and locator.can_solve() and await locator.solve_and_sync():
            sky, _ = video.topocentric(body.target, mount.location, Time.now())
            hit = await locator.look(await locator.move_to(mount.corrected(sky)))
        if hit is None:
            origin = await mount.belief()
            hit = await locator.search(origin)
        if hit is None:
            reach = details.get("search_reach_deg", body.search_radius)
            await locator.move_to(mount.corrected(video.topocentric(body.target, mount.location, Time.now())[0]))
            raise ValueError(
                f"{name} was not found within {reach:g}° of the GoTo position. The mount's pointing error is larger "
                "than the search covered. Center the target by hand with the mount arrows (or a finder), press "
                "'Sync mount on target', then GoTo again; or increase the search radius.")
        error = None
        if locator.planet:
            await locator.bring_inward(hit)
        else:
            hit = await locator.resolve(hit)
            if hit is None:
                raise ValueError(f"The {name} disk was found but no limb could be fitted. "
                                 "Check the exposure, focus and effective focal length.")
            if locator.large_disk():
                error = await locator.trilaterate()
    finally:
        await controller.stop()
    if error is None:
        if progress:
            progress(f"{name} found. Calibrating and centering")
        error = await video.SolarSystemAutoCenter.center(controller, body, mount, radius, stop, details=details)
    # The body is centered: teach the mount where it really points.
    sky, _ = video.topocentric(body.target, mount.location, Time.now())
    believed = await mount.belief()
    try:
        details.setdefault("pointing_error_arcmin", round(believed.separation(sky).arcmin, 1))
        details["mount_sync"] = await mount.sync(sky)
    except (ValueError, indi.Unsupported) as exc:
        details["mount_sync"] = f"not synced: {exc}"
    return error
