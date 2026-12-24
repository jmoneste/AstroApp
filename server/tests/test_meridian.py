import asyncio

import pytest

from astroapp import meridian
from astroapp.mount_workflows import Pointing


def test_meridian_window_fits_exposures_and_prefers_next_gap():
    settings = meridian.MeridianFlip(minutes_after=5, max_minutes_after=10)
    assert not meridian.flip_due(2, 360, settings)
    assert meridian.flip_due(4, 390, settings)
    assert meridian.flip_due(6, 1, settings)
    pause = meridian.MeridianFlip(minutes_after=5, max_minutes_after=10, pause_before=3)
    assert not meridian.flip_due(-5, 60, pause)
    assert meridian.flip_due(-5, 180, pause)
    with pytest.raises(ValueError):
        meridian.MeridianFlip(minutes_after=10, max_minutes_after=5)


@pytest.mark.parametrize("changes_side", [True, False])
def test_meridian_flip_waits_recenters_and_restarts_guiding(monkeypatch, changes_side):
    events = []
    clock = iter([-2, -2, 5])
    phases = []
    monkeypatch.setattr(meridian, "minutes_from_meridian", lambda *_: next(clock))

    class Mount:
        url, path, location = "fake", "/mount/", None
        pier = 1

        async def read(self, field):
            return self.pier if field == "sideofpier" else True

        async def slew(self, target, stop):
            events.append("slew")
            if changes_side:
                self.pier = 0

    async def stop_guider(stop):
        events.append("stop-guiding")
        return True

    async def restart_guider(stop):
        events.append("restart-guiding")

    async def set_mount(url, path, *, Tracking):
        events.append("tracking-on" if Tracking else "tracking-off")

    async def center(*args, already_pointed, meridian_options):
        assert meridian_options is options
        assert already_pointed
        events.append("center")

    async def wait(seconds, stop):
        assert seconds >= 0

    monkeypatch.setattr(meridian, "stop_guider", stop_guider)
    monkeypatch.setattr(meridian, "restart_guider", restart_guider)
    monkeypatch.setattr(meridian.local_indi, "put", set_mount)
    monkeypatch.setattr(meridian.motion, "center", center)
    monkeypatch.setattr(meridian, "wait", wait)
    options = meridian.MeridianFlip(pause_before=3)
    operation = meridian.flip_if_due(object(), Mount(), Pointing(ra=30, dec=40), 1,
                                    options, asyncio.Event(), lambda *_: None, lambda phase,due=None: phases.append((phase,due)))
    if changes_side:
        assert asyncio.run(operation) is True
        assert [phase for phase,_ in phases] == ["flipping","flipping"]
        assert events == ["stop-guiding", "tracking-off", "tracking-on", "slew", "center", "restart-guiding"]
    else:
        with pytest.raises(ValueError, match="change of pier side"):
            asyncio.run(operation)
        assert events == ["stop-guiding", "tracking-off", "tracking-on", "slew"]


def test_waiting_reports_remaining_time_before_slew(monkeypatch):
    clock=iter([1,3,5])
    monkeypatch.setattr(meridian,"minutes_from_meridian",lambda *_:next(clock))
    monkeypatch.setattr(meridian.time,"time",lambda:1000)
    class Mount:
        location=None
        async def read(self,field):
            return False
    async def wait(seconds,stop):
        pass
    monkeypatch.setattr(meridian,"wait",wait)
    phases=[]
    asyncio.run(meridian.wait_for_transit(Mount(),None,meridian.MeridianFlip(),asyncio.Event(),lambda *_:None,
                                          lambda phase,due:phases.append((phase,due))))
    assert phases==[("waiting",pytest.approx(1000+240/1.0027379)),
                    ("waiting",pytest.approx(1000+120/1.0027379))]


def test_manual_imaging_rejects_a_plan_for_a_different_field(monkeypatch):
    import astropy.units as u
    from astropy.coordinates import EarthLocation, SkyCoord, TETE
    from astropy.time import Time

    location=EarthLocation.from_geodetic(-84.0706,9.9346,1230)
    stamp=Time("2026-12-21T00:56:17",scale="utc")
    monkeypatch.setattr(meridian.Time,"now",classmethod(lambda cls:stamp))
    actual=SkyCoord(1.1425806756946635*u.hourangle,3.9942578125*u.deg,
                    frame=TETE(obstime=stamp,location=location)).icrs
    planned=Pointing(ra=83.63320833333333,dec=22.014472222222224)
    class Mount:
        from types import SimpleNamespace
        config=SimpleNamespace(pointing_tolerance_arcsec=30)
        async def belief(self):
            return actual
    with pytest.raises(meridian.PointingMismatch,match="Update the plan"):
        asyncio.run(meridian.imaging_pointing(Mount(),planned,False))
    assert asyncio.run(meridian.imaging_pointing(Mount(),planned,False,acknowledged=True))==planned
    matching=Pointing(ra=actual.ra.deg,dec=actual.dec.deg)
    assert asyncio.run(meridian.imaging_pointing(Mount(),matching,False))==matching
    assert asyncio.run(meridian.imaging_pointing(Mount(),planned,True))==planned
    assert abs(meridian.minutes_from_meridian(matching.sky(),location))<15
    assert meridian.minutes_from_meridian(planned.sky(),location)<-240


def test_already_flipped_mount_does_not_slew_with_time_only_policy(monkeypatch):
    from astroapp.mount_workflows import Pointing
    monkeypatch.setattr(meridian, "minutes_from_meridian", lambda *_: 30)
    class Mount:
        location = None
        async def read(self, field):
            assert field == "sideofpier"
            return 0
    assert asyncio.run(meridian.flip_if_due(None, Mount(), Pointing(ra=85,dec=-2), 10,
                       meridian.MeridianFlip(use_pier_side=False), asyncio.Event(), lambda *_: None)) is False


@pytest.mark.parametrize("already_pointed", [False, True])
def test_centering_does_not_slew_back_across_meridian(monkeypatch, already_pointed):
    from types import SimpleNamespace
    actions = []

    class Mount:
        location = None
        config = SimpleNamespace(solve_filterwheel=None, solve_filter_slot=None, solve_focal_mm=450,
                                 pointing_tolerance_arcsec=30, solve_exposure=3)
        async def read(self, field):
            return 0
        async def slew(self, sky, stop, **kw):
            actions.append(sky.ra.deg)

    class Camera:
        async def read(self, member, **kwargs):
            return 1920

    async def probe(*args, **kwargs):
        return {"ra_icrs_deg": 97.5, "dec_icrs_deg": 5}, None

    async def configuration(*args):
        return meridian.motion.SolveDefaults(), None

    monkeypatch.setattr(meridian, "minutes_from_meridian", lambda sky, loc: (98.25 - sky.ra.deg)*4)
    monkeypatch.setattr(meridian.motion, "solve_configuration", configuration)
    monkeypatch.setattr(meridian.motion, "probe", probe)
    with pytest.raises(ValueError, match="reverse flip"):
        asyncio.run(meridian.motion.center(Camera(), Mount(), Pointing(ra=98, dec=5), asyncio.Event(),
                                           lambda *_: None, already_pointed=already_pointed,
                                           meridian_options=meridian.MeridianFlip()))
    assert actions == ([] if already_pointed else [98])
