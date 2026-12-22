"""PHD2-style calibration, multi-star lock and meridian flip handling.

The simulated rig matches an off-axis guider on a C8 with a 0.72x reducer:
about 0.41 arcsec per guide pixel, so ordinary seeing moves the star a pixel
or more between frames, plus Dec backlash and RA periodic error."""
import asyncio

import numpy as np
import pytest

from astroapp import guiding
from astroapp.guide_measurements import AxisCorrection, GuideStarSet, calibration_axis


SCALE = 206.265*2.9/(2032*.72)
RATE = .5
PIXELS_PER_SECOND = 15*RATE/SCALE


def rotation(angle, mirror=False):
    turn = np.radians(angle)
    return np.array([[np.cos(turn), -np.sin(turn)], [np.sin(turn), np.cos(turn)]]) @ np.diag([-1 if mirror else 1, 1])


class Rig:
    """Mount + sky + guide camera with seeing, backlash and periodic error."""

    def __init__(self, angle=35, mirror=True, jitter=1.0, backlash=1.5, periodic=6., seed=4):
        self.optics = rotation(angle, mirror)
        self.sky = np.zeros(2)      # (west, north) pixels of mount motion
        self.jitter = jitter
        self.backlash = backlash    # seconds of North/South pulse absorbed on reversal
        self.slack = backlash       # remaining slack before Dec moves
        self.dec_direction = -1     # last Dec drive direction (start: South)
        self.periodic = periodic    # pixels amplitude of RA periodic error
        self.time = 0.
        self.random = np.random.default_rng(seed)
        self.pulses = []
        self.origins = np.array([[120.3, 95.7], [60.2, 140.1], [170.9, 60.4], [80.4, 50.2], [150.1, 150.8]])
        self.snr = np.array([1800., 900., 700., 600., 500.])
        self.hidden = set()

    async def pulse(self, axis, seconds):
        self.pulses.append((axis, seconds))
        self.time += abs(seconds)+.2
        if axis == 0:
            self.sky[0] += seconds*PIXELS_PER_SECOND
        else:
            direction = int(np.sign(seconds))
            amount = abs(seconds)
            if direction != self.dec_direction:
                self.slack = self.backlash
                self.dec_direction = direction
            taken = min(self.slack, amount)
            self.slack -= taken
            self.sky[1] += direction*(amount-taken)*PIXELS_PER_SECOND
        return round(seconds*1000)

    def field(self):
        self.time += 1.5
        drift = np.array([self.periodic*np.sin(2*np.pi*self.time/480), 0.])
        seeing = self.random.normal(0, self.jitter, 2)
        return self.optics @ (self.sky+drift)+seeing

    async def expose(self, *args):
        y, x = np.mgrid[:200, :220]
        pixels = np.full(x.shape, 300.)+self.random.normal(0, 6, x.shape)
        offset = self.field()
        for index, (center, flux) in enumerate(zip(self.origins+offset, self.snr)):
            if index not in self.hidden:
                pixels += flux*np.exp(-((x-center[0])**2+(y-center[1])**2)/(2*1.6**2))
        return np.clip(pixels, 0, 65535).astype(np.uint16)


def simulated_guider(monkeypatch, tmp_path, rig, **settings):
    from astroapp.database import connection, migrate
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"astro.sqlite"))
    migrate()
    guider = guiding.Guider()
    profile = guiding.GuideProfile(name="OAG", camera=2, mount=4, focal_length=2032*.72, exposure=.05,
                                   frame_delay=0, settle_seconds=1, **settings)
    with connection() as db:
        db.execute("INSERT INTO guide_profiles VALUES(1,?,?,?,?,?)",
                   (profile.name, profile.camera, profile.mount, profile.model_dump_json(), 0.))

    class Camera:
        def __init__(self, *args):
            pass

        async def read(self, name, optional=False):
            return {"connected": True, "camerastate": 0, "pixelsizex": 2.9, "maxbinx": 1, "maxbiny": 1,
                    "camerasizex": 220, "camerasizey": 200, "numx": 220, "numy": 200, "maxadu": 65535}[name]

        async def write(self, *args, **kwargs):
            pass

    async def check_mount():
        pass
    rig.pier = 0

    async def context():
        return {"camera": "cam", "mount": "mount", "pier": rig.pier, "declination": 10, "rate": RATE,
                "focal_length": profile.focal_length, "binning": 1}

    async def calibration_step(profile, *, scale):
        from astroapp.guide_measurements import phd2_calibration_step
        step = phd2_calibration_step(scale, RATE, 10)
        return {"ra_ms": step, "dec_ms": step, "steps": 12, "guide_rate": RATE, "saved": False}

    async def mount_read(member, optional=False):
        if member == "sideofpier":
            return rig.pier
        raise guiding.local_indi.Unsupported(member)

    monkeypatch.setattr(guiding, "profile_calibration_step", calibration_step)
    monkeypatch.setattr(guiding.acquisition, "Camera", Camera)
    for name, value in {"check_mount": check_mount, "calibration_context": context, "pulse": rig.pulse,
                        "expose": rig.expose, "mount_read": mount_read}.items():
        monkeypatch.setattr(guider, name, value)
    return guider, profile


def expected_matrix(rig):
    """True pixel motion per second of West and North pulse."""
    return rig.optics @ np.diag([PIXELS_PER_SECOND, PIXELS_PER_SECOND])


def test_old_dec_acceptance_rejects_many_noisy_oag_calibrations():
    # Evidence for the reported DEC failures: the previous step-by-step DEC
    # acceptance rejects a large share of calibrations once seeing moves the
    # star ~2 px per frame, which is ordinary at OAG image scale.
    from astroapp.guide_measurements import engaged_dec_samples
    random = np.random.default_rng(2)
    rejected = 0
    for _ in range(100):
        step = SCALE*2/(15*RATE)
        points, elapsed, position, slack = [], 0., 0., 1.5
        for index in range(41):
            if index:
                taken = min(slack, step)
                slack -= taken
                position += (step-taken)*PIXELS_PER_SECOND
                elapsed += step
            drift = np.array([3*np.sin(index/6), 0.])
            points.append((elapsed, np.array([0., position])+drift+random.normal(0, 2., 2)))
            if position >= 25:
                break
        ra = np.array([1., 0.])
        if engaged_dec_samples(points, ra, minimum_travel=25) is None and engaged_dec_samples(points, ra) is None:
            rejected += 1
    assert rejected >= 15


@pytest.mark.parametrize("angle,mirror,jitter", [(35, True, 1.), (-120, False, 1.), (70, True, 2.)])
def test_phd2_calibration_succeeds_with_seeing_backlash_and_periodic_error(monkeypatch, tmp_path, angle, mirror, jitter):
    rig = Rig(angle, mirror, jitter=jitter)
    guider, profile = simulated_guider(monkeypatch, tmp_path, rig)

    async def run():
        await guider.configure(1, profile, "Calibrating")
        await asyncio.wait_for(guider.task, 60)
    asyncio.run(run())
    assert not guider.error, guider.error
    result = guider.calibration_status
    assert result["saved"] and result["ra_ms"] == 150
    assert 8 <= result["ra_steps"] <= 16 and 8 <= result["dec_steps"] <= 16
    truth = expected_matrix(rig)
    for column in range(2):
        measured, expected = guider.matrix[:, column], truth[:, column]
        assert np.linalg.norm(measured) == pytest.approx(np.linalg.norm(expected), rel=.2)
        cosine = measured@expected/np.linalg.norm(measured)/np.linalg.norm(expected)
        assert cosine > np.cos(np.radians(12))
    assert result["backlash_ms"] > 0
    # Calibration returns the star close to where it started.
    assert np.linalg.norm(rig.sky) < 6


def test_assume_dec_orthogonal_removes_ra_drift_from_dec(monkeypatch, tmp_path):
    rig = Rig(20, False, periodic=25.)
    guider, profile = simulated_guider(monkeypatch, tmp_path, rig, assume_dec_orthogonal=True)

    async def run():
        await guider.configure(1, profile, "Calibrating")
        await asyncio.wait_for(guider.task, 60)
    asyncio.run(run())
    assert not guider.error, guider.error
    assert guider.calibration_status["orthogonality_error"] < .01


def test_dec_that_never_moves_fails_with_actionable_message(monkeypatch, tmp_path):
    rig = Rig(0, False, backlash=1e9)
    guider, profile = simulated_guider(monkeypatch, tmp_path, rig)

    async def run():
        await guider.configure(1, profile, "Calibrating")
        await asyncio.wait_for(guider.task, 120)
    asyncio.run(run())
    assert "did not move North" in guider.error and "Dec clutch" in guider.error


def test_primary_star_loss_promotes_backup_without_moving_lock():
    stars = [{"x": 50., "y": 50., "snr": 80., "hfd": 3.}, {"x": 120., "y": 40., "snr": 40., "hfd": 3.},
             {"x": 90., "y": 130., "snr": 30., "hfd": 3.}]
    lock = GuideStarSet(stars)
    shift = np.array([1.2, -.7])
    moved = [{**star, "x": star["x"]+shift[0], "y": star["y"]+shift[1]} for star in stars]
    measured, _ = lock.update(moved, np.zeros(2), 10)
    assert measured == pytest.approx(shift, abs=1e-6)
    # The primary disappears (cloud, satellite trail, edge): backups keep the
    # same displacement and one of them becomes the primary.
    event = None
    for _ in range(3):
        measured, event = lock.update(moved[1:], shift, 10) if event is None else lock.update(moved[1:], shift, 10)
        assert measured == pytest.approx(shift, abs=1e-6)
        if event:
            break
    assert event and lock.promotions == 1
    assert lock.primary["snr"] == 40.


def test_secondary_stars_refine_and_reject_a_disagreeing_star():
    random = np.random.default_rng(3)
    stars = [{"x": 40.+30*i, "y": 60.+17*i, "snr": 50., "hfd": 3.} for i in range(6)]
    lock = GuideStarSet(stars)
    shift = np.array([.3, .2])
    moved = []
    for index, star in enumerate(stars):
        noise = random.normal(0, .3, 2) if index else np.zeros(2)
        bad = np.array([6., 0.]) if index == 5 else np.zeros(2)
        moved.append({**star, "x": star["x"]+shift[0]+noise[0]+bad[0], "y": star["y"]+shift[1]+noise[1]})
    measured, _ = lock.update(moved, np.zeros(2), 10)
    assert lock.last_used == 5
    assert measured == pytest.approx(shift, abs=.25)


def test_resistswitch_needs_three_deflections_or_a_large_one():
    axis = AxisCorrection()
    minimum = .1
    assert axis.correction(.3, 0, "resist", 1, minimum, 480, 1, 5) == 0
    assert axis.correction(.3, 1, "resist", 1, minimum, 480, 1, 5) == 0
    assert axis.correction(.35, 2, "resist", 1, minimum, 480, 1, 5) == pytest.approx(-.35)
    # A single opposite deflection is resisted.
    assert axis.correction(-.2, 3, "resist", 1, minimum, 480, 1, 5) == 0
    # A large one (over 3x min-move) switches at once with fast switch.
    assert axis.correction(-.5, 4, "resist", 1, minimum, 480, 1, 5) == pytest.approx(.5)
    slow = AxisCorrection()
    slow.side = 1
    assert slow.correction(-.5, 0, "resist", 1, minimum, 480, 1, 5, fast_switch=False) == 0


def test_hysteresis_matches_phd2_formula():
    axis = AxisCorrection()
    first = axis.correction(1., 0, "hysteresis", .7, .1, 480, 1, 5, hysteresis=.1)
    assert first == pytest.approx(-(.9*1.)*.7)
    second = axis.correction(1., 1, "hysteresis", .7, .1, 480, 1, 5, hysteresis=.1)
    assert second == pytest.approx(-((.9+.1*.63)*.7))


def guide_until(guider, condition, steps=300):
    async def wait():
        for _ in range(steps):
            if condition():
                return True
            await asyncio.sleep(.02)
        return False
    return wait()


def test_guiding_survives_primary_loss_and_live_meridian_flip(monkeypatch, tmp_path):
    rig = Rig(35, True, jitter=.15, backlash=0, periodic=0)
    guider, profile = simulated_guider(monkeypatch, tmp_path, rig, reverse_dec_after_flip=False)

    async def run():
        await guider.configure(1, profile, "Calibrating")
        await asyncio.wait_for(guider.task, 60)
        assert not guider.error, guider.error
        calibrated = guider.matrix.copy()
        await guider.configure(1, profile, "Guiding")
        try:
            assert await guide_until(guider, lambda: guider.star_set is not None and len(guider.history) > 2)
            # Lose the primary: guiding continues on a promoted backup.
            primary = guider.star_set.primary
            hidden = int(np.argmin(np.linalg.norm(rig.origins-[primary["x"], primary["y"]], axis=1)))
            rig.hidden.add(hidden)
            assert await guide_until(guider, lambda: guider.star_set.promotions >= 1)
            rig.sky += np.array([4., 3.])
            assert await guide_until(guider, lambda: np.linalg.norm(rig.sky) < 1.)
            # The mount flips by itself (OnStep-style): the image rotates 180
            # degrees and this mount does not reverse Dec output.
            rig.optics = -rig.optics
            rig.optics[:, 1] *= -1
            rig.pier = 1
            guider.pier_checked = -1e9
            assert await guide_until(guider, lambda: guider.session_pier == 1)
            assert guider.matrix[:, 0] == pytest.approx(-calibrated[:, 0])
            assert guider.matrix[:, 1] == pytest.approx(calibrated[:, 1])
            rig.sky += np.array([-3., 4.])
            assert await guide_until(guider, lambda: np.linalg.norm(rig.sky) < 1.)
        finally:
            await guider.stop_capture()
        assert not guider.error, guider.error
    asyncio.run(run())


def test_onstep_reverses_dec_after_flip(monkeypatch, tmp_path):
    rig = Rig(0, False)
    guider, profile = simulated_guider(monkeypatch, tmp_path, rig)
    guider.profile = profile
    monkeypatch.setattr(guider, "mount_is_onstep", lambda: True)
    flipped = guider.flip(np.array([[5., 1.], [-1., 5.]]))
    assert flipped == pytest.approx(np.array([[-5., -1.], [1., -5.]]))


def test_bright_primary_outlier_cannot_move_the_multistar_lock():
    stars=[{"x":50.+30*i,"y":50.+17*i,"snr":10000. if i==0 else 100.,"hfd":3.}
           for i in range(9)]
    lock=GuideStarSet(stars)
    moved=[{**star,"x":star["x"]+(6 if i==0 else .25),
            "y":star["y"]+(5 if i==0 else -.2)} for i,star in enumerate(stars)]
    for _ in range(2):
        shift,_=lock.update(moved,np.zeros(2),15)
        assert shift==pytest.approx([.25,-.2],abs=.01)
        assert lock.last_used==8
    assert lock.promotions==1


def test_bidirectional_ra_calibration_cancels_tracking_drift(monkeypatch):
    guide=guiding.Guider()
    guide.profile=guiding.GuideProfile(name="EQ6-R",camera=25,mount=2,focal_length=400,
        exposure=1,assume_dec_orthogonal=True)
    guide.scale=3.02
    guide.context={"rate":.5,"declination":0}
    guide.calibration_status={"ra_ms":850,"dec_ms":850,"guide_rate":.5,"saved":False}
    guide.frame=np.zeros((200,220),dtype=np.uint16)
    guide.mode="Calibrating"
    origins=np.array([[110.,100.],[55.,70.],[170.,130.]])
    position=np.zeros(2)
    calls=0
    async def pulse(axis,seconds):
        position[axis]+=2.5*seconds
        return round(seconds*1000)
    async def measure():
        nonlocal calls
        calls+=1
        drift=np.array([-.425*calls,0.])
        return [{"x":float(x),"y":float(y),"snr":100.,"hfd":3.}
                for x,y in origins+position+drift]
    monkeypatch.setattr(guide,"pulse",pulse)
    monkeypatch.setattr(guide,"store_matrix",lambda matrix:setattr(guide,"matrix",matrix))
    asyncio.run(guide.calibrate(measure))
    assert guide.calibration_status["saved"]
    assert guide.matrix[0,0]==pytest.approx(2.5,rel=.07)
    assert guide.calibration_status["rate_ratio"]==pytest.approx(1,abs=.08)
