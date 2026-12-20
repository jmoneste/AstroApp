"""Solar-system GoTo against a mount with a real pointing error.

The fake mount reports the commanded coordinates while actually pointing a
fixed offset away, exactly like an unsynced mount after a GoTo. INDI sync
removes the offset."""
import asyncio
import time

import astropy.units as u
import numpy as np
import pytest
from astropy.coordinates import SkyCoord
from astropy.time import Time

from astroapp import body_search, local_indi, mount_workflows as motion, video


BODY = SkyCoord(150*u.deg, 12*u.deg, frame="icrs")


class ErrantMount(motion.Mount):
    def __init__(self, error_east, error_north, *, can_sync=True):
        super().__init__(local_indi.URL, motion.MountConfig(server_id=1, number=1, latitude=10, longitude=-84, elevation=0))
        self.system = 2
        self.believed = BODY
        self.error = (error_east, error_north)
        self.can_sync = can_sync
        self.slews = 0

    @property
    def actual(self):
        return self.believed.spherical_offsets_by(self.error[0]*u.arcsec, self.error[1]*u.arcsec)

    async def read(self, member):
        raise ValueError("Fake mount exposes slews only")

    async def current(self):
        return self.believed.ra.hour, self.believed.dec.deg

    async def check_target_altitude(self, goal):
        pass

    async def slew(self, goal, stop, **kwargs):
        video.motion.ensure_not_cancelled(stop)
        self.slews += 1
        self.believed = SkyCoord(goal.icrs.ra, goal.icrs.dec, frame="icrs")


@pytest.fixture
def fake_sync(monkeypatch):
    mounts = []

    async def put(url, path, **params):
        mount = mounts[0]
        if path.endswith("synctocoordinates"):
            if not mount.can_sync:
                raise local_indi.Unsupported("no sync")
            synced = SkyCoord(params["RightAscension"]*u.hourangle, params["Declination"]*u.deg, frame="icrs")
            # The true pointing is unchanged; the mount's belief now matches it.
            actual = mount.actual
            mount.believed = synced
            east, north = synced.spherical_offsets_to(actual)
            mount.error = (east.arcsec, north.arcsec)
            return
        raise AssertionError(path)
    monkeypatch.setattr(local_indi, "put", put)
    motion.POINTING_OFFSETS.clear()
    return mounts


class Controller:
    url = local_indi.URL
    device = {}
    bayer = None
    snapshotting = False

    def __init__(self, mount, scale, width, height, render, angle=0, mirror=False):
        self.mount = mount
        turn = np.radians(angle)
        self.orientation = np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]]) @ \
            np.diag([-1 if mirror else 1, 1])
        self.scale = scale
        self.width, self.height = width, height
        self.pitch = 2.9
        self.sensor = video.ROI(x=0, y=0, width=width, height=height)
        self.window = self.sensor
        self.queue = asyncio.Queue()
        self.render = render
        self.frames = 0

    async def stop(self):
        pass

    async def update(self, *args, **kwargs):
        pass

    async def frame(self, depth, timeout=8):
        await asyncio.sleep(.02)
        self.frames += 1
        east, north = self.mount.actual.spherical_offsets_to(BODY)
        dx, dy = self.orientation @ [east.arcsec/self.scale, north.arcsec/self.scale]
        x = (self.width-1)/2 + dx
        y = (self.height-1)/2 + dy
        yy, xx = np.mgrid[:self.height, :self.width]
        return self.render(xx, yy, x, y), time.time_ns()

    async def first_frame(self, settings, allow_snapshot):
        return self.window, await self.frame(16)


def run_search(monkeypatch, fake_sync, mount, controller, request, radius_px, distance):
    fake_sync.append(mount)
    monkeypatch.setattr(video, "topocentric", lambda *_: (BODY, distance))
    monkeypatch.setattr(video, "apparent_radius", lambda *_: radius_px)
    monkeypatch.setattr(video, "preview_white_balance_enabled", lambda *_: False)
    monkeypatch.setattr(video, "run", video.VideoRun())
    monkeypatch.setattr(body_search, "night_at", lambda *_: False)
    details = {}
    error = asyncio.run(body_search.locate_and_center(controller, request, mount, asyncio.Event(), details))
    return error, details


def test_search_offsets_cover_rings_in_perimeter_order():
    offsets = body_search.search_offsets(10, 25)
    assert len(offsets) == 8+16+24
    assert all(max(abs(e), abs(n)) == 10 for e, n in offsets[:8])
    steps = [np.hypot(a[0]-b[0], a[1]-b[1]) for a, b in zip(offsets[8:24], offsets[9:24])]
    assert max(steps) <= 10*np.sqrt(2)+1e-6


@pytest.mark.parametrize("angle,mirror", [(0, False), (137, True)])
def test_planet_found_by_spiral_search_and_mount_synced(monkeypatch, fake_sync, angle, mirror):
    focal = 2032
    scale = 206.265*2.9/focal
    # GoTo lands 6 arcmin away: about three fields of view.
    mount = ErrantMount(-250, 260)
    radius = 4

    def render(xx, yy, x, y):
        return (200+25000*np.exp(-((xx-x)**2+(yy-y)**2)/(2*radius**2))).astype(np.uint16)
    controller = Controller(mount, scale, 480, 360, render, angle, mirror)
    request = video.CenterRequest(mode="planetary", target="neptune", method="planet", server=1, camera=1,
                                  exposure_ms=20, focal_length=focal, tolerance=4, center=True)
    error, details = run_search(monkeypatch, fake_sync, mount, controller, request, radius, 29*u.au)
    assert error <= 4
    assert details["search_fields"] > 1
    assert details["mount_sync"] == "mount sync"
    assert mount.actual.separation(BODY).arcsec < 5*scale
    # After the sync the mount knows where it points.
    assert mount.believed.separation(mount.actual).arcsec < 5*scale
    assert isinstance(details["_calibration"], video.LockCalibration)


def test_sun_found_degrees_away_with_wide_field(monkeypatch, fake_sync):
    scale = 7.
    radius = 975/scale
    mount = ErrantMount(-3600*1.3, 3600*.9)

    def render(xx, yy, x, y):
        disk = ((xx-x)**2+(yy-y)**2) < radius**2
        return (150+disk*(20000+800*np.sin(xx/9))).astype(np.uint16)
    controller = Controller(mount, scale, 320, 220, render)
    controller.pitch = 7*350/206.265
    request = video.CenterRequest(mode="solar", target="sun", method="disk", server=1, camera=1, exposure_ms=5,
                                  focal_length=350, tolerance=5, center=True, search_radius=3)
    error, details = run_search(monkeypatch, fake_sync, mount, controller, request, radius, 1*u.au)
    assert error <= 5
    assert mount.actual.separation(BODY).arcsec < 6*scale
    assert 90 < details["pointing_error_arcmin"] < 100
    assert mount.believed.separation(mount.actual).arcsec < 6*scale


@pytest.mark.parametrize("angle,mirror", [(0, False), (-62, True)])
def test_inside_large_disk_walks_to_limb_then_centers(monkeypatch, fake_sync, angle, mirror):
    # Quark-style field: the solar disk is ~20 fields across.
    scale = .8
    radius = 975/scale
    mount = ErrantMount(400, -250)

    def render(xx, yy, x, y):
        disk = ((xx-x)**2+(yy-y)**2) < radius**2
        texture = 1500*np.sin(xx/7+yy/11)
        return (120+disk*(18000+texture)).astype(np.uint16)
    controller = Controller(mount, scale, 160, 120, render, angle, mirror)
    controller.pitch = scale*3000/206.265
    request = video.CenterRequest(mode="solar", target="sun", method="disk", server=1, camera=1, exposure_ms=5,
                                  focal_length=3000, tolerance=6, center=True)
    error, details = run_search(monkeypatch, fake_sync, mount, controller, request, radius, 1*u.au)
    assert error <= 6
    # The center is estimated from the limb while the sensor sits inside the disk.
    assert "trilateration" in details["centering_method"]
    assert mount.actual.separation(BODY).arcsec < 8*scale


def test_unsyncable_mount_keeps_app_offset_for_next_goto(monkeypatch, fake_sync):
    focal = 2032
    scale = 206.265*2.9/focal
    mount = ErrantMount(-180, 120, can_sync=False)
    radius = 4

    def render(xx, yy, x, y):
        return (200+25000*np.exp(-((xx-x)**2+(yy-y)**2)/(2*radius**2))).astype(np.uint16)
    controller = Controller(mount, scale, 480, 360, render)
    request = video.CenterRequest(mode="planetary", target="neptune", method="planet", server=1, camera=1,
                                  exposure_ms=20, focal_length=focal, tolerance=4, center=True)
    _, details = run_search(monkeypatch, fake_sync, mount, controller, request, radius, 29*u.au)
    assert "app pointing offset" in details["mount_sync"]
    # A later GoTo with the stored offset lands on the body directly.
    mount.believed = mount.corrected(BODY)
    assert mount.actual.separation(BODY).arcsec < 6*scale


def test_moon_plate_solve_sync_at_night_skips_search(monkeypatch, fake_sync):
    scale = 3.
    radius = 930/scale
    mount = ErrantMount(3600*2.5, -3600*1.5)

    def render(xx, yy, x, y):
        disk = ((xx-x)**2+(yy-y)**2) < radius**2
        return (100+disk*25000).astype(np.uint16)
    controller = Controller(mount, scale, 640, 420, render)
    controller.pitch = 2.9
    focal = 206.265*2.9/scale
    solves = []

    async def probe(camera, mount_, seconds, stop, update, **kwargs):
        solves.append(seconds)
        actual = mount.actual
        return {"ra_icrs_deg": actual.ra.deg, "dec_icrs_deg": actual.dec.deg}, Time.now().utc.to_datetime()

    class Camera:
        def __init__(self, *args):
            pass

        async def read(self, key):
            return {"exposuremin": .001, "exposuremax": 300}[key]
    monkeypatch.setattr(body_search.motion, "probe", probe)
    monkeypatch.setattr(body_search.acq, "Camera", Camera)
    monkeypatch.setattr(body_search.shutil, "which", lambda *_: "solve-field")
    fake_sync.append(mount)
    monkeypatch.setattr(video, "topocentric", lambda *_: (BODY, 384400*u.km))
    monkeypatch.setattr(video, "apparent_radius", lambda *_: radius)
    monkeypatch.setattr(video, "preview_white_balance_enabled", lambda *_: False)
    monkeypatch.setattr(video, "run", video.VideoRun())
    monkeypatch.setattr(body_search, "night_at", lambda *_: True)
    request = video.CenterRequest(mode="lunar", target="moon", method="disk", server=1, camera=1, exposure_ms=5,
                                  focal_length=focal, tolerance=5, center=True)
    details = {}
    error = asyncio.run(body_search.locate_and_center(controller, request, mount, asyncio.Event(), details))
    assert error <= 5
    assert len(solves) == 1
    assert "search_fields" not in details
    assert details["pointing_error_arcmin"] > 100


def test_search_gives_actionable_error_when_out_of_reach(monkeypatch, fake_sync):
    focal = 2032
    scale = 206.265*2.9/focal
    mount = ErrantMount(3600*3, 0)

    def render(xx, yy, x, y):
        return (200+25000*np.exp(-((xx-x)**2+(yy-y)**2)/32)).astype(np.uint16)
    controller = Controller(mount, scale, 480, 360, render)
    request = video.CenterRequest(mode="planetary", target="jupiter", method="planet", server=1, camera=1,
                                  exposure_ms=20, focal_length=focal, tolerance=4, center=True, search_radius=.05)
    with pytest.raises(ValueError, match="Sync mount on target"):
        run_search(monkeypatch, fake_sync, mount, controller, request, 4, 5*u.au)


@pytest.mark.parametrize("fills_sensor", [False, True])
def test_target_lock_holds_a_drifting_target(monkeypatch, fills_sensor):
    from astroapp import acquisition

    scale = .5
    drift = 4.  # arcsec per second east, e.g. imperfect lunar rate
    mount = ErrantMount(0, 0)
    begin = time.monotonic()

    def actual():
        return mount.believed.spherical_offsets_by((time.monotonic()-begin)*drift*u.arcsec, 0*u.arcsec)

    class LockMount(ErrantMount):
        pass

    async def read(member):
        return {"equatorialsystem": 2, "tracking": True}.get(member) if member in {"equatorialsystem", "tracking"} \
            else (_ for _ in ()).throw(ValueError("unsupported"))
    mount.read = read
    monkeypatch.setattr(video.motion, "Mount", lambda *args: mount)

    async def identity(*args):
        return "mount"
    monkeypatch.setattr(video.motion, "identity", identity)
    monkeypatch.setattr(video.acq, "server_url", lambda _: local_indi.URL)
    monkeypatch.setattr(video.acq, "coordinator", acquisition.Coordinator())
    monkeypatch.setattr(video, "topocentric", lambda *_: (BODY, 1*u.au))
    radius = 3000 if fills_sensor else 60
    monkeypatch.setattr(video, "apparent_radius", lambda *_: radius)
    state = video.VideoRun()
    monkeypatch.setattr(video, "run", state)
    video.CALIBRATIONS.clear()

    class Source:
        pitch = 2.9
        width, height = 240, 180
        window = video.ROI(x=0, y=0, width=240, height=180)

    yy, xx = np.mgrid[:180, :240]
    texture = 2500*np.sin(xx/5.)*np.cos(yy/7.)+1800*np.sin((xx+yy)/11.)

    def render():
        east, north = actual().spherical_offsets_to(BODY)
        x, y = 119.5+east.arcsec/scale, 89.5+north.arcsec/scale
        if fills_sensor:
            shifted = np.roll(np.roll(texture, round(y-89.5), 0), round(x-119.5), 1)
            return (15000+shifted).astype(np.uint16), (x, y)
        disk = ((xx-x)**2+(yy-y)**2) < radius**2
        return (100+disk*20000).astype(np.uint16), (x, y)

    async def exercise():
        stop = asyncio.Event()

        engaged = {}
        trace = []

        async def produce():
            while not stop.is_set():
                frame, point = render()
                state.raw = frame, time.time_ns()
                if state.lock and state.lock.state.startswith("Locked"):
                    engaged.setdefault("point", point)
                    trace.append(point)
                await asyncio.sleep(.05)
        state.source, state.endpoint = Source(), (1, 1)
        producer = asyncio.create_task(produce())
        request = video.LockRequest(server=1, camera=1, mount=mount.config, mode="solar", target="sun", method="disk",
                                    focal_length=206.265*2.9/scale, deadband=2)
        video.start_target_lock(request)
        await asyncio.sleep(9)
        lock = state.lock
        _, (x, y) = render()
        status = lock.status()
        await video.stop_lock()
        stop.set()
        await producer
        return status, engaged["point"], trace, lock
    status, start, trace, lock = asyncio.run(exercise())
    assert status["active"], status
    assert status["method"] == ("surface detail" if fills_sensor else "disk limb")
    assert status["corrections"] >= 3
    # Without corrections the target would drift 8 px each second.
    settled = np.array(trace[len(trace)//2:])
    assert np.max(np.ptp(settled, axis=0)) < 6, np.ptp(settled, axis=0)
    if not fills_sensor:
        assert np.max(np.abs(settled-status["anchor"])) < 4
    assert lock.state == "Released"
    assert video.acq.coordinator.mount_job is None
