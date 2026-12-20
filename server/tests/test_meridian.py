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

    async def center(*args, already_pointed):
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
