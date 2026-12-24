"""Safety stop, restart recovery, alerts, filter offsets and upkeep without hardware."""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from astroapp import acquisition, automation, local_indi
from astroapp.database import connection, migrate
from astroapp.main import app
from astroapp.security import initialize_admin

PLAN = {"server_id": 1, "camera": 1, "target": "M 42", "groups": [{"seconds": 60, "count": 5}]}


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    monkeypatch.setattr(automation, "watch", automation.Watch())
    monkeypatch.setattr(acquisition, "coordinator", acquisition.Coordinator())
    migrate()


def job(ident, state, **changes):
    with connection() as db:
        db.execute("INSERT INTO acquisition_jobs(id,server_id,camera,identity,target,plan,scheduled_at,state,created_at) "
                   "VALUES(?,1,1,'cam','M 42',?,0,?,0)", (ident, json.dumps(PLAN | changes), state))


def read(ident):
    with connection() as db:
        return tuple(db.execute("SELECT state,detail FROM acquisition_jobs WHERE id=?", (ident,)).fetchone())


def configure(**changes):
    settings = automation.Settings(**changes)
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('automation',?)", (settings.model_dump_json(),))
    return settings


def titles():
    return [title for _, title, _ in automation.watch.alerts]


class Rig:
    """Answers the few driver questions the automation asks."""

    def __init__(self, monkeypatch):
        self.values = {"telescope/2/connected": True, "telescope/2/slewing": False, "telescope/2/canpark": True,
                       "telescope/2/atpark": False, "telescope/2/parkbusy": False, "telescope/2/tracking": True,
                       "camera/1/connected": True, "camera/1/camerastate": 0,
                       "safetymonitor/3/issafe": True, "switch/4/powerstatus": {"voltage": 12.6}}
        self.sent = []
        self.devices = [{"DeviceType": kind, "DeviceNumber": number, "DeviceName": name, "Connected": True}
                        for kind, number, name in (("telescope", 2, "Mount"), ("safetymonitor", 3, "Cloud sensor"),
                                                   ("switch", 4, "Power box"))]

        async def get(url, path):
            return self.values[path.removeprefix("/devices/")]

        async def put(url, path, **values):
            self.sent.append((path.rsplit("/", 1)[1], values))
            if path.endswith("/park"):
                self.values["telescope/2/atpark"] = True

        async def devices(url):
            return self.devices
        monkeypatch.setattr(local_indi, "get", get)
        monkeypatch.setattr(local_indi, "put", put)
        monkeypatch.setattr(local_indi, "devices", devices)


async def weather(settings, seconds, step=10, start=0):
    for now in range(start, start+seconds+1, step):
        await automation.check_safety(settings, clock=lambda now=now: now)
    if automation.watch.task:
        await automation.watch.task


def test_interrupted_jobs_are_kept_unless_they_cannot_continue():
    job("night", "EXPOSING")
    job("preview", "EXPOSING", preview=True)
    job("side", "DOWNLOADING", cohort="c", cohort_size=2)
    job("done", "COMPLETED")
    acquisition.acquire_controller().close()
    assert read("night") == ("PAUSED", automation.INTERRUPTED)
    assert read("preview")[0] == read("side")[0] == "FAILED"
    assert read("done")[0] == "COMPLETED"


def test_stopping_the_server_pauses_the_running_plan():
    job("night", "EXPOSING")

    async def scenario():
        stop = asyncio.Event()

        async def capture():
            await stop.wait()
            acquisition.state("night", "ABORTED")
        acquisition.coordinator.active["night"] = ("cam", ("url", 1), stop, asyncio.create_task(capture()))
        await acquisition.coordinator.shutdown()
    asyncio.run(scenario())
    assert read("night") == ("PAUSED", automation.INTERRUPTED)


@pytest.mark.parametrize(("enabled", "away", "connected", "expected"), [
    (True, 60, True, "SCHEDULED"), (False, 60, True, "PAUSED"),
    (True, 3600, True, "PAUSED"), (True, 60, False, "PAUSED")])
def test_automatic_resume_needs_permission_a_short_gap_and_a_live_mount(monkeypatch, enabled, away, connected, expected):
    rig = Rig(monkeypatch)
    rig.values["telescope/2/connected"] = connected
    monkeypatch.setattr(automation, "RESUME_PATIENCE", .05)
    configure(resume_after_restart=enabled)
    job("night", "PAUSED", mount={"number": 2})
    with connection() as db:
        db.execute("UPDATE acquisition_jobs SET detail=?", (automation.INTERRUPTED,))
    jobs, _ = automation.interruption()
    asyncio.run(automation.resume_interrupted(jobs, away, sleep=lambda _: asyncio.sleep(.01)))
    assert read("night")[0] == expected
    assert len(automation.watch.alerts) == 1


def test_jobs_paused_by_the_user_never_resume_by_themselves():
    job("mine", "PAUSED")
    assert automation.interruption()[0] == []


def test_safety_stop_waits_then_pauses_plans_and_parks_once(monkeypatch):
    rig = Rig(monkeypatch)
    settings = configure(safety_enabled=True, confirm_seconds=60)
    job("later", "SCHEDULED")
    rig.values["safetymonitor/3/issafe"] = False
    asyncio.run(weather(settings, 50))
    assert rig.sent == [] and read("later")[0] == "SCHEDULED"
    asyncio.run(weather(settings, 60, start=60))
    assert [name for name, _ in rig.sent] == ["park"]
    assert read("later")[0] == "PAUSED" and "Cloud sensor" in read("later")[1]
    assert titles() == ["Safety stop", "Mount is safe"]
    assert acquisition.coordinator.mount_job is None
    rig.values["safetymonitor/3/issafe"] = True
    asyncio.run(weather(settings, 10, start=200))
    assert automation.watch.tripped == "" and read("later")[0] == "PAUSED"


def test_a_passing_cloud_does_nothing(monkeypatch):
    rig = Rig(monkeypatch)
    settings = configure(safety_enabled=True)
    rig.values["safetymonitor/3/issafe"] = False
    asyncio.run(weather(settings, 40))
    rig.values["safetymonitor/3/issafe"] = True
    asyncio.run(weather(settings, 10, start=50))
    rig.values["safetymonitor/3/issafe"] = False
    asyncio.run(weather(settings, 40, start=70))
    assert rig.sent == []


def test_low_voltage_and_home_action(monkeypatch):
    rig = Rig(monkeypatch)
    rig.values["switch/4/powerstatus"] = {"voltage": 11.1}
    asyncio.run(weather(configure(safety_enabled=True), 90))
    assert rig.sent == [], "Voltage is ignored until a minimum is set"
    asyncio.run(weather(configure(safety_enabled=True, voltage_minimum=11.5, safety_action="home"), 90, start=100))
    assert [name for name, _ in rig.sent] == ["gohome", "tracking"]


def test_lost_sensor_alerts_without_moving_the_mount(monkeypatch):
    rig = Rig(monkeypatch)
    settings = configure(safety_enabled=True)
    asyncio.run(weather(settings, 10))
    rig.devices = rig.devices[:1]
    asyncio.run(weather(settings, 300, start=20))
    assert rig.sent == [] and titles() == ["Safety reading lost"]


def test_failed_parking_stops_tracking_and_alerts(monkeypatch):
    rig = Rig(monkeypatch)
    normal = local_indi.put

    async def put(url, path, **values):
        if path.endswith("/park"):
            raise ValueError("driver refused")
        await normal(url, path, **values)
    monkeypatch.setattr(local_indi, "put", put)
    rig.values["safetymonitor/3/issafe"] = False
    asyncio.run(weather(configure(safety_enabled=True), 70))
    assert rig.sent == [("tracking", {"Tracking": False})]
    assert titles()[-1] == "Check the mount now"


def test_alerts_survive_an_offline_period_in_order(monkeypatch):
    configure(alerts_enabled=True, alert_topic="long-secret-topic")
    sent, online = [], [False]

    async def post(settings, title, message):
        if not online[0]:
            raise automation.httpx.ConnectError("offline")
        sent.append(title)
    monkeypatch.setattr(automation, "post", post)
    automation.notify("One", "")
    automation.notify("Two", "")
    asyncio.run(automation.deliver())
    assert sent == [] and "not delivered" in automation.watch.alert_error
    online[0] = True
    asyncio.run(automation.deliver())
    assert sent == ["One", "Two"] and automation.watch.alert_error == ""


class NtfyStandIn(BaseHTTPRequestHandler):
    """The two ntfy calls AstroApp makes: publish as JSON to the root, and the health check."""

    def reply(self, value):
        body = json.dumps(value).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply({"healthy": self.path == "/v1/health"})

    def do_POST(self):
        self.server.received.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self.reply({})

    def log_message(self, *arguments):
        pass


def test_alerts_use_the_private_server_without_internet(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), NtfyStandIn)
    server.received = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ASTROAPP_ALERT_SERVER", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # An internet proxy must not be used for this server.
    # Settings saved before the private server existed move to it.
    old = automation.Settings(alerts_enabled=True, alert_topic="long-secret-topic").model_dump(exclude={"alert_local"})
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('automation',?)", (json.dumps(old),))
    automation.notify("M 42: imaging finished", "All frames are saved")
    asyncio.run(automation.deliver())
    assert server.received == [("/", {"topic": "long-secret-topic", "title": "M 42: imaging finished", "message": "All frames are saved"})]
    service = asyncio.run(automation.alert_service())
    assert service["running"] and service["host"].endswith(".local:2586")
    server.shutdown()
    server.server_close()
    assert not asyncio.run(automation.alert_service())["running"]
    automation.notify("Later", "")
    asyncio.run(automation.deliver())
    assert len(automation.watch.alerts) == 1


def test_job_alerts_skip_previews():
    job("night", "EXPOSING")
    job("preview", "EXPOSING", preview=True)
    acquisition.state("preview", "FAILED", "no frame")
    acquisition.state("night", "FAILED", "Camera did not answer")
    assert [(title, text) for _, title, text in automation.watch.alerts] == [("M 42: imaging failed", "Camera did not answer")]


def test_repeated_problems_do_not_flood():
    for _ in range(5):
        automation.notify("Guiding problem", "", key="guiding")
    assert len(automation.watch.alerts) == 1


def test_old_guide_samples_are_removed_but_sessions_stay():
    now = time.time()
    with connection() as db:
        db.execute("INSERT INTO guide_profiles(id,name,camera,mount,settings,modified) VALUES(1,'p',1,2,'{}',0)")
        db.execute("INSERT INTO guide_sessions(id,profile_id,mode,started) VALUES(1,1,'Guiding',0)")
        db.executemany("INSERT INTO guide_samples(session_id,utc,payload) VALUES(1,?,'{}')",
                       [(now-200*86400,)]*12000+[(now,)]*3)
    assert automation.prune_guide_samples(0) == 0
    assert automation.prune_guide_samples(180) == 12000
    with connection() as db:
        assert db.execute("SELECT COUNT(*) FROM guide_samples").fetchone()[0] == 3
        assert db.execute("SELECT COUNT(*) FROM guide_sessions").fetchone()[0] == 1


@pytest.mark.parametrize(("previous", "slot", "expected"), [(0, 1, 5120), (1, 0, 4880), (0, 0, None), (0, 9, None)])
def test_filter_offset_moves_by_the_difference(monkeypatch, previous, slot, expected):
    state = {"position": 5000}

    async def get(url, path):
        return {"focusoffsets": [10, 130], "connected": True, "absolute": True, "ismoving": False, "maxstep": 10000,
                "minstep": 0, "maxincrement": 10000, "position": state["position"]}[path.rsplit("/", 1)[1]]

    async def put(url, path, Position):
        state["position"] = Position
    monkeypatch.setattr(local_indi, "get", get)
    monkeypatch.setattr(local_indi, "put", put)
    asyncio.run(acquisition.apply_filter_offset("url", 1, previous, slot, 7, None, asyncio.Event()))
    assert state["position"] == (expected or 5000)
    state["position"] = 5000
    with pytest.raises(ValueError, match="travel limit"):
        asyncio.run(acquisition.apply_filter_offset("url", 1, 0, 1, 7, 5010, asyncio.Event()))


def test_settings_are_private_and_validated():
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        assert client.get("/api/automation").status_code == 401
        client.post("/api/login", json={"password": "test-password-long-enough"})
        settings = client.get("/api/automation").json()["settings"]
        assert not any(settings[key] for key in ("resume_after_restart", "safety_enabled", "alerts_enabled", "apply_filter_offsets"))
        assert client.put("/api/automation", json=settings | {"alerts_enabled": True, "alert_topic": "short"}).status_code == 422
        assert client.put("/api/automation", json=settings | {"alert_server": "https://user@host"}).status_code == 422
        assert client.put("/api/automation", json=settings | {"alert_topic": "my-secret-topic"}).status_code == 200
        assert client.post("/api/automation/test-alert").status_code == 409
        client.post("/api/accounts", json={"username": "guest", "password": "tester-long-password", "role": "operator"})
        client.post("/api/logout")
        client.post("/api/login", json={"username": "guest", "password": "tester-long-password"})
        assert client.get("/api/automation").json()["settings"]["alert_topic"] == ""
        assert client.put("/api/automation", json=settings).status_code == 403


def test_server_power_requires_administrator_confirmation(monkeypatch):
    requested = []

    async def power(*, action):
        requested.append(action)

    monkeypatch.setattr(acquisition, "poweroff_service", power)
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        path = "/api/settings/server-power"
        assert client.post(path, json={"action": "reboot", "confirmed": True}).status_code == 401
        client.post("/api/login", json={"password": "test-password-long-enough"})
        assert client.post(path, json={"action": "reboot", "confirmed": False}).status_code == 400
        assert client.post(path, json={"action": "unexpected", "confirmed": True}).status_code == 422
        assert not requested
        for action in ("reboot", "poweroff"):
            assert client.post(path, json={"action": action, "confirmed": True}).status_code == 200
            acquisition.coordinator.powering_off = False
        assert requested == ["reboot", "poweroff"]
        client.post("/api/accounts", json={"username": "guest", "password": "tester-long-password", "role": "operator"})
        client.post("/api/logout")
        client.post("/api/login", json={"username": "guest", "password": "tester-long-password"})
        assert client.post(path, json={"action": "poweroff", "confirmed": True}).status_code == 403
        assert requested == ["reboot", "poweroff"]


def test_filter_focus_skips_none_and_saves_absolute_positions(monkeypatch):
    from astroapp import focus, filter_settings
    from types import SimpleNamespace
    selected, saved, moved = [], [], []
    slots = [{"name":"Red","filter_id":1,"position":None,"narrowband":False},
             {"name":"NONE","filter_id":None,"position":None,"narrowband":False},
             {"name":"Blue","filter_id":2,"position":None,"narrowband":False}]
    async def prepare(url,wheel,slot,stop):
        selected.append(slot)
        return slot,slots[slot]["name"],0
    class Device:
        def __init__(self,*args): pass
        async def initialize(self): return 5000
        async def move(self,position,stop): moved.append(position)
    async def autofocus(policy,camera,server,stop):
        return 5000+100*selected[-1]
    monkeypatch.setattr(acquisition,"prepare_filter",prepare)
    monkeypatch.setattr(focus,"FocusDevice",Device)
    monkeypatch.setattr(focus,"automatic_refocus",autofocus)
    monkeypatch.setattr(filter_settings,"save",lambda wheel,values,profile_id: saved.append([item["position"] for item in values]))
    monkeypatch.setattr(focus,"run",focus.FocusRun())
    focus.run.state={"camera":1}
    asyncio.run(focus.measure_filter_positions(focus.FilterFocusCommand(profile_id=1,server=1),SimpleNamespace(url="test"),2,3,slots,0,4900))
    assert selected == [0,2,0]
    assert saved == [[5000,None,None],[5000,None,5200]]
    assert moved == [5000]
    assert focus.run.state["state"] == "Completed"
