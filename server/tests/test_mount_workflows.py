import asyncio
from datetime import datetime, timezone

import pytest

from astroapp import mount_workflows as motion
from astroapp.acquisition import Plan


def config(**changes):
    values=dict(server_id=1,number=0,latitude=10,longitude=-84,elevation=300,
                minimum_altitude=20,maximum_hour_angle=6,clearance_confirmed=True,identity="test")
    return motion.MountConfig(**{**values,**changes})


def test_scheduled_mount_does_not_require_legacy_safety_limits():
    plan = Plan(server_id=1,camera=0,target="test",groups=[{"seconds":1}],mount=config(),
                pointings=[{"ra":120,"dec":45}],start="2025-06-04T18:00:00Z")
    assert "maximum_hour_angle" not in plan.mount.model_dump()
    assert "safety_number" not in plan.mount.model_dump()


def test_center_waits_for_first_successful_solve(monkeypatch):
    actions=[]
    class MountFixture:
        config=config()
        async def slew(self, target, stop, *, correction_deg=None):
            actions.append(("slew",target.ra.deg,correction_deg))

    class Camera:
        async def read(self, member):
            return 1920 if member == "numx" else 1080

    async def fake_probe(camera, mount, seconds, stop, update, *, use_filter, solve_options, exposure_multiplier=1):
        assert use_filter
        actions.append(("solve",seconds))
        return {"ra_icrs_deg":119 if len(actions)==2 else 120,"dec_icrs_deg":45}, datetime.now(timezone.utc)

    monkeypatch.setattr(motion,"probe",fake_probe)
    monkeypatch.setattr(motion,"solve_defaults",motion.SolveDefaults)
    asyncio.run(motion.center(Camera(),MountFixture(),motion.Pointing(ra=120,dec=45),asyncio.Event(),lambda *_:None))
    assert [action[0] for action in actions]==["slew","solve","slew","solve"]
    assert actions[0][1] == 120
    assert actions[2][1] == pytest.approx(121,abs=.01)
    assert actions[0][2] is None
    assert actions[2][2] == pytest.approx(.7071,abs=.001)


def test_polar_takes_three_frames_and_two_equal_ra_steps(monkeypatch):
    commands=[]
    class MountFixture:
        config=config()
        async def current(self):
            return 23.5,30
        async def slew_driver(self,ra,dec,stop):
            commands.append(("slew",ra,dec))

    async def fake_probe(camera,mount,seconds,stop,update):
        commands.append(("probe",seconds))
        return {"ra_icrs_deg":2,"dec_icrs_deg":3,"positive_y_angle_at_center_deg_east_of_north":20,"parity":"positive"},datetime.now(timezone.utc)

    import astroapp.astronomy as astronomy
    monkeypatch.setattr(motion,"probe",fake_probe)
    monkeypatch.setattr(astronomy,"polar_alignment",lambda data: {"count":len(data.samples)})
    result=asyncio.run(motion.polar(object(),MountFixture(),motion.PolarConfig(degrees=15),asyncio.Event(),lambda *_:None))
    assert result["count"]==3
    assert result["reference"]["angle"]==20
    assert commands==[("probe",3),("slew",.5,30),("probe",3),("slew",1.5,30),("probe",3)]


def test_mount_slew_rejects_busy_guider(monkeypatch):
    from types import SimpleNamespace
    from astroapp import guiding
    monkeypatch.setattr(guiding,"guider",SimpleNamespace(moves_mount=True))
    with pytest.raises(ValueError,match="Stop guiding"):
        asyncio.run(motion.require_idle_guider())


def test_centering_tolerance_accepts_arcseconds_and_reads_legacy_plans():
    baseline=config().model_dump()
    baseline.pop("pointing_tolerance_arcsec")
    assert motion.MountConfig.model_validate({**baseline,"pointing_tolerance_arcsec":5}).pointing_tolerance_arcsec==5
    assert motion.MountConfig.model_validate({**baseline,"pointing_tolerance_arcmin":3}).pointing_tolerance_arcsec==180


def test_slew_rate_uses_largest_for_goto_and_slows_for_corrections():
    rates=[{"id":label,"label":label} for label in ("600x","1x","20x","60x","120x")]
    assert motion.select_slew_rate(rates)=="600x"
    assert motion.select_slew_rate(rates,.05)=="1x"
    assert motion.select_slew_rate(rates,.3)=="20x"
    assert motion.select_slew_rate(rates,1)=="120x"


def test_target_altitude_explains_horizon_and_profile_minimum(monkeypatch):
    import astropy.units as u
    from astropy.coordinates import AltAz, SkyCoord
    from astropy.time import Time
    from datetime import datetime,timezone

    stamp=Time.now()
    mount=motion.Mount("fixture",config(minimum_altitude=35))
    async def read(member):
        assert member=="siteclock"
        return {"latitude":10,"longitude":-84,"elevation":300,
                "utc":datetime.now(timezone.utc).isoformat(),"sampled_at":datetime.now(timezone.utc).isoformat()}
    monkeypatch.setattr(mount,"read",read)
    frame=AltAz(obstime=stamp,location=mount.location)
    for angle,error in [(-10,"below the horizon"),(20,"below the configured 35° minimum")]:
        target=SkyCoord(az=90*u.deg,alt=angle*u.deg,frame=frame).icrs
        with pytest.raises(ValueError,match=error) as raised:
            asyncio.run(mount.check_target_altitude(target))
        assert "mount’s location and time" in str(raised.value)


@pytest.mark.parametrize(("filter_connected","expected"), [(True, (12,180)), (False, (8,100))])
def test_centering_exposure_uses_current_filter_and_restores_gain(monkeypatch,filter_connected,expected):
    from types import SimpleNamespace
    import numpy as np
    from astroapp import astronomy

    choices = config().model_copy(update={
        "solve_filterwheel": 7, "solve_filters": {2: motion.SolveFilter(exposure=12, gain=180)},
    })
    events = []

    class Camera:
        url = "indi"
        base = "/devices/camera/1/"

        async def read(self, key, **_):
            return {"exposuremin": .1, "exposuremax": 90, "numx": 8, "numy": 8, "maxadu": 65535,
                    "camerastate": 0, "canabortexposure": True, "gain": 40, "imageready": True}[key]

        async def write(self, key, **params):
            events.append((key, params))

    async def get(url, path):
        return filter_connected if path.endswith("connected") else 2

    async def image(*args):
        return np.zeros((8, 8), dtype=np.uint16)

    async def solve(*args):
        assert events[-1] == ("gain", {"Gain": 40})
        return {"solved": True}

    monkeypatch.setattr(motion.local_indi, "get", get)
    monkeypatch.setattr(motion.local_indi, "camera_image", image)
    monkeypatch.setattr(astronomy, "solve_path", solve)
    monkeypatch.setattr(motion, "solve_defaults", lambda:motion.SolveDefaults(exposure=8,gain=100))
    asyncio.run(motion.probe(Camera(), SimpleNamespace(config=choices), 3, asyncio.Event(),
                             lambda *args, **kwargs: None, use_filter=True))
    assert events == [
        ("gain", {"Gain": expected[1]}), ("startexposure", {"Duration": expected[0], "Light": True}),
        ("gain", {"Gain": 40}),
    ]


def test_narrow_center_uses_pixel_scale_and_retries_with_longer_exposure(monkeypatch):
    from fastapi import HTTPException

    class Camera:
        async def read(self, member, optional=False):
            return {"numx": 1920, "numy": 1080, "pixelsizex": 2.9, "binx": 1}[member]

    class MountFixture:
        config = config(solve_focal_mm=2350)

        async def slew(self, target, stop):
            pass

    options = []

    async def probe(camera, mount, seconds, stop, update, **kwargs):
        options.append(kwargs)
        if len(options) == 1:
            raise HTTPException(422, "Unsolved")
        return {"ra_icrs_deg": 120, "dec_icrs_deg": 45}, datetime.now(timezone.utc)

    monkeypatch.setattr(motion, "probe", probe)
    monkeypatch.setattr(motion,"solve_defaults",motion.SolveDefaults)
    asyncio.run(motion.center(Camera(), MountFixture(), motion.Pointing(ra=120, dec=45),
                              asyncio.Event(), lambda *args: None))
    assert options[0]["solve_options"]["scale"] == pytest.approx(.2545, rel=.001)
    assert options[0]["solve_options"]["downsample"] == 1
    assert options[1]["exposure_multiplier"] == 1.5
    assert options[1]["solve_options"]["downsample"] == 1
    assert options[1]["solve_options"]["timeout"] == 85


def test_narrowband_settings_increase_exposure_and_gain_within_driver_limits():
    class Camera:
        async def read(self, member, optional=False):
            return {"exposuremax": 30, "gain": 120, "gainlimits": [0, 600]}[member]

    enabled = motion.SolveDefaults(narrowband=True, narrowband_exposure=45)
    assert asyncio.run(motion.narrowband_settings(Camera(), enabled, 3, None)) == (30, 450)
    disabled = motion.SolveDefaults()
    assert asyncio.run(motion.narrowband_settings(Camera(), disabled, 3, None)) == (3, None)


def test_filter_mode_selects_independent_retry_defaults(monkeypatch):
    from types import SimpleNamespace
    defaults=motion.SolveDefaults(narrowband=True,retries=3,narrowband_retries=7)
    monkeypatch.setattr(motion,"solve_defaults",lambda:defaults)
    async def get(url,path):
        return True if path.endswith("connected") else 2
    monkeypatch.setattr(motion.local_indi,"get",get)
    mount=SimpleNamespace(config=config(solve_filterwheel=7,solve_filters={2:motion.SolveFilter(narrowband=False)}))
    selected,preset=asyncio.run(motion.solve_configuration(SimpleNamespace(url="indi"),mount))
    assert not selected.narrowband and selected.retries==3
    mount.config.solve_filters[2]=motion.SolveFilter(narrowband=True,exposure=19,gain=123)
    selected,preset=asyncio.run(motion.solve_configuration(SimpleNamespace(url="indi"),mount))
    assert selected.narrowband and selected.narrowband_retries==7
    assert preset.exposure==19 and preset.gain==123


def test_verified_center_overrides_raw_mount_position_only_at_same_pointing(monkeypatch):
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    mount = motion.Mount("test", config())
    reported = SkyCoord(85*u.deg, -4*u.deg)
    measured = SkyCoord(83.8*u.deg, -5.4*u.deg)
    async def belief():
        return reported
    monkeypatch.setattr(mount, "belief", belief)
    monkeypatch.setitem(motion.VERIFIED_POINTINGS, mount.config.identity,
                        (reported, measured, motion.time.monotonic()))
    assert asyncio.run(mount.verified_belief()).separation(measured).arcsec < 0.01
    reported = SkyCoord(90*u.deg, -4*u.deg)
    assert asyncio.run(mount.verified_belief()).separation(reported).arcsec < 0.01


def test_center_selects_and_restores_filter_on_failure(monkeypatch):
    from astroapp import acquisition
    from types import SimpleNamespace
    actions=[]
    current=2
    async def prepare(url,wheel,slot,stop):
        nonlocal current
        original=current
        if slot is not None:
            current=slot
            actions.append(slot)
        return current,"filter",original
    async def center(*args,**kwargs):
        assert current==1
        raise ValueError("solver failed")
    monkeypatch.setattr(acquisition,"prepare_filter",prepare)
    monkeypatch.setattr(motion,"center_with_filter",center)
    mount=SimpleNamespace(config=config(solve_filterwheel=7,solve_filter_slot=1))
    with pytest.raises(ValueError,match="solver failed"):
        asyncio.run(motion.center(SimpleNamespace(url="indi"),mount,motion.Pointing(ra=1,dec=1),asyncio.Event(),lambda *_:None))
    assert actions==[1,2]


@pytest.mark.parametrize("measured_ra", [119.9, 110])
def test_reframe_solves_before_slew_and_limits_adjustments(monkeypatch, measured_ra):
    actions=[]
    class MountFixture:
        config=config()
        async def belief(self):
            return motion.Pointing(ra=120.4,dec=45).sky()
        async def check_target_altitude(self,target):
            pass
        async def slew(self,target,stop,*,correction_deg):
            actions.append(("slew",target.ra.deg,correction_deg))
    class Camera:
        async def read(self,member):
            return 1920
    async def probe(*args,**kwargs):
        actions.append(("solve",))
        return {"ra_icrs_deg":measured_ra if len(actions)==1 else 120,"dec_icrs_deg":45},datetime.now(timezone.utc)
    monkeypatch.setattr(motion,"probe",probe)
    monkeypatch.setattr(motion,"solve_defaults",motion.SolveDefaults)
    run=motion.center(Camera(),MountFixture(),motion.Pointing(ra=120,dec=45),asyncio.Event(),lambda *_:None,reframe=True)
    if measured_ra==110:
        with pytest.raises(ValueError,match="larger move"):
            asyncio.run(run)
        assert actions==[("solve",)]
    else:
        asyncio.run(run)
        assert [action[0] for action in actions]==["solve","slew","solve"]
        assert actions[1][1]==pytest.approx(120.5,abs=.001)
        assert actions[1][2]==pytest.approx(.07071,abs=.001)
