"""Wi-Fi switching and hotspot fallback against a simulated adapter."""
import importlib.machinery
import importlib.util
import json
import re
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from astroapp.main import app
from astroapp.security import initialize_admin

SOURCE = Path(__file__).resolve().parents[2]/"packaging"/"astroapp-network"


@pytest.fixture(scope="module")
def service():
    loader = importlib.machinery.SourceFileLoader("astroapp_network_service", str(SOURCE))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class Air:
    """One radio, the networks in range and the profiles NetworkManager holds."""

    def __init__(self, service):
        self.service = service
        self.range = {}
        self.profiles = {}
        self.active = ""
        self.state = "disconnected"
        self.cable = []
        self.joined = 0
        self.ap = True
        self.found, self.scanned_at = [], None

    def device(self):
        return {"name": "wlan0", "state": self.state, "uuid": self.active}

    def wired(self):
        return self.cable

    def wifi_address(self, device):
        return "10.42.0.1" if self.active == self.service.HOTSPOT_UUID else "192.168.0.128"

    def saved(self):
        return [{"uuid": ident, "ssid": ssid} for ident, (ssid, _) in self.profiles.items()
                if ident != self.service.HOTSPOT_UUID]

    def scan(self, device, rescan=True):
        assert self.active != self.service.HOTSPOT_UUID, "The radio cannot scan while hosting"
        self.found = [{"ssid": ssid, "signal": 70, "security": "WPA2"} for ssid in self.range]
        self.scanned_at = 1.
        return self.found

    def can_host(self, device):
        return self.ap

    def clients(self, device):
        return self.joined

    def write(self, ident, text):
        ssid = bytes(map(int, re.search(r"^ssid=([\d;]+)$", text, re.M)[1].strip(";").split(";"))).decode()
        password = re.search(r"^psk=(.*)$", text, re.M)
        self.profiles[ident] = (ssid, password and password[1])

    def delete(self, ident):
        self.profiles.pop(ident, None)
        if self.active == ident:
            self.down(ident)

    def up(self, ident, device, wait=45):
        ssid, password = self.profiles[ident]
        if ident != self.service.HOTSPOT_UUID:
            if ssid not in self.range:
                raise self.service.NetworkError("The network is out of range")
            if password != self.range[ssid]:
                raise self.service.NetworkError("The password was not accepted")
        self.active, self.state = ident, "connected"

    def down(self, ident):
        self.active, self.state = "", "disconnected"

    def radio_on(self):
        pass


class Clock:
    internet = False
    written = None

    def synchronized(self):
        return self.internet

    def write(self, epoch):
        self.written = epoch


class Vpn:
    state = "NeedsLogin"

    def status(self):
        return {"installed": True, "state": self.state, "addresses": ["100.64.0.7"] if self.state == "Running" else [],
                "name": "", "url": "https://login.tailscale.com/a/test" if self.state == "Waiting" else ""}

    def connect(self):
        self.state = "Waiting"

    def disconnect(self):
        self.state = "Stopped"


@pytest.fixture
def rig(service, tmp_path):
    air = Air(service)
    now = [1000.]
    manager = service.Manager(air, tmp_path/"hotspot.json", sleep=lambda _: None, clock=lambda: now[0],
                              system_clock=Clock(), vpn=Vpn())
    manager.now = now

    def settle():
        for thread in threading.enumerate():
            if thread is not threading.current_thread() and thread.name.endswith("(perform)"):
                thread.join(5)
    manager.settle = settle
    return manager, air


def idle(manager, seconds):
    for _ in range(int(seconds/5)):
        manager.now[0] += 5
        manager.tick()


def home(air):
    air.range["Home"] = "home-password"
    air.profiles["home"] = ("Home", "home-password")
    air.up("home", "wlan0")


def test_hotspot_starts_only_after_the_grace_period(rig, service):
    manager, air = rig
    idle(manager, service.GRACE)
    assert air.active == ""
    idle(manager, 5)
    assert air.active == service.HOTSPOT_UUID
    assert air.profiles[service.HOTSPOT_UUID] == ("AstroApp", manager.settings["password"])


def test_no_hotspot_with_a_cable_or_wifi_or_when_turned_off(rig, service):
    manager, air = rig
    air.cable = [{"interface": "enp1s0", "address": "192.168.0.5"}]
    idle(manager, 300)
    assert air.active == ""
    air.cable = []
    home(air)
    idle(manager, 300)
    assert air.active == "home"
    air.down("home")
    manager.configure_hotspot("AstroApp", "field-password", False)
    idle(manager, 300)
    assert air.active == ""


def test_short_dropout_does_not_start_the_hotspot(rig):
    manager, air = rig
    home(air)
    air.down("home")
    idle(manager, 30)
    air.up("home", "wlan0")
    idle(manager, 10)
    air.down("home")
    idle(manager, 30)
    assert air.active == ""


def test_unused_hotspot_returns_to_a_saved_network(rig, service):
    manager, air = rig
    home(air)
    del air.range["Home"]
    air.down("home")
    idle(manager, 60)
    assert air.active == service.HOTSPOT_UUID
    air.range["Home"] = "home-password"
    air.joined = 1
    idle(manager, 2*service.RETRY)
    assert air.active == service.HOTSPOT_UUID, "A connected phone must never be dropped"
    air.joined = None
    idle(manager, 2*service.RETRY)
    assert air.active == service.HOTSPOT_UUID, "An unknown client count counts as in use"
    air.joined = 0
    idle(manager, service.RETRY+5)
    assert air.active == "home"


def test_hotspot_comes_back_when_no_saved_network_is_in_range(rig, service):
    manager, air = rig
    air.profiles["home"] = ("Home", "home-password")
    idle(manager, 60+2*service.RETRY)
    assert air.active == service.HOTSPOT_UUID


def test_manual_hotspot_stays_on(rig, service):
    manager, air = rig
    home(air)
    manager.start_hotspot()
    manager.settle()
    assert manager.job["state"] == "done"
    idle(manager, 3*service.RETRY)
    assert air.active == service.HOTSPOT_UUID
    manager.stop_hotspot()
    manager.settle()
    assert air.active == "home"


def test_join_from_the_hotspot(rig, service):
    manager, air = rig
    idle(manager, 60)
    air.range["Star Party"] = "clear-skies"
    manager.connect("Star Party", "clear-skies")
    manager.settle()
    assert manager.job["state"] == "done", manager.job
    assert air.profiles[air.active][0] == "Star Party"


@pytest.mark.parametrize("start", ["hotspot", "wifi"])
def test_wrong_password_rolls_back(rig, service, start):
    manager, air = rig
    if start == "wifi":
        home(air)
    else:
        idle(manager, 60)
    before, profiles = air.active, dict(air.profiles)
    air.range["Neighbor"] = "right-password"
    manager.connect("Neighbor", "wrong-password")
    manager.settle()
    assert manager.job["state"] == "failed"
    assert "password was not accepted" in manager.job["detail"]
    assert "wrong-password" not in json.dumps(manager.job)
    assert air.active == before
    assert air.profiles == profiles
    assert not manager.busy


def test_new_password_replaces_the_saved_one_only_when_it_works(rig):
    manager, air = rig
    home(air)
    manager.connect("Home", "mistyped-password")
    manager.settle()
    assert air.saved() == [{"uuid": "home", "ssid": "Home"}]
    air.range["Home"] = "changed-password"
    manager.connect("Home", "changed-password")
    manager.settle()
    assert [item["ssid"] for item in air.saved()] == ["Home"]
    assert air.profiles[air.active] == ("Home", "changed-password")


def test_adapter_without_hotspot_support_keeps_its_network(rig):
    manager, air = rig
    home(air)
    air.ap = False
    manager.start_hotspot()
    manager.settle()
    assert "cannot create a hotspot" in manager.job["detail"]
    assert air.active == "home"


def test_settings_survive_a_restart_and_are_private(rig, service, tmp_path):
    manager, air = rig
    manager.configure_hotspot("Observatory", "field-password", False)
    path = tmp_path/"hotspot.json"
    assert path.stat().st_mode & 0o777 == 0o600
    assert service.Manager(air, path).settings == {"ssid": "Observatory", "password": "field-password", "auto": False}


@pytest.mark.parametrize("ssid", ["a;b\\c", "x]\n[connection", "", "é"*17])
def test_network_names_cannot_inject_settings(service, ssid):
    try:
        service.check_ssid(ssid)
    except service.NetworkError:
        return
    text = service.keyfile("id", "name", ssid, " pass\\word ")
    assert f"ssid={''.join(f'{byte};' for byte in ssid.encode())}\n" in text
    assert "psk=\\spass\\\\word\\s\n" in text


def test_nmcli_output_with_escaped_separators(service):
    assert service.fields(r"My\:Net\\5G:70:WPA2 WPA3:*") == ["My:Net\\5G", "70", "WPA2 WPA3", "*"]


@pytest.fixture
def client(rig, service, tmp_path, monkeypatch):
    manager, air = rig
    path = tmp_path/"control.sock"
    server = service.Server(str(path), service.Handler)
    server.manager = manager
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    monkeypatch.setenv("ASTROAPP_NETWORK_SOCKET", str(path))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        yield client
    server.shutdown()
    server.server_close()


def test_api_reaches_the_service_and_protects_the_password(client, rig):
    manager, air = rig
    home(air)
    assert client.get("/api/network").status_code == 401
    client.post("/api/login", json={"password": "test-password-long-enough"})
    status = client.get("/api/network").json()
    assert status["mode"] == "wifi" and status["ssid"] == "Home"
    assert status["hotspot"]["password"] == manager.settings["password"]
    assert client.get("/api/network/scan").json()["networks"][0]["ssid"] == "Home"
    air.range["Star Party"] = "clear-skies"
    assert client.post("/api/network/connect", json={"ssid": "Star Party", "password": "short"}).status_code == 422
    reply = client.post("/api/network/connect", json={"ssid": "Star Party", "password": "clear-skies"})
    assert reply.status_code == 202
    assert "clear-skies" not in reply.text
    manager.settle()
    assert client.get("/api/network").json()["ssid"] == "Star Party"
    assert client.delete("/api/network/saved/home").status_code == 200
    assert client.delete("/api/network/saved/home").status_code == 409

    client.post("/api/accounts", json={"username": "guest", "password": "tester-long-password", "role": "operator"})
    client.post("/api/logout")
    client.post("/api/login", json={"username": "guest", "password": "tester-long-password"})
    assert "password" not in client.get("/api/network").json()["hotspot"]
    assert client.get("/api/network/scan").status_code == 403
    assert client.post("/api/network/hotspot/start").status_code == 403


def test_clock_is_set_only_without_internet_time(client, rig, monkeypatch):
    manager, _ = rig
    client.post("/api/login", json={"password": "test-password-long-enough"})
    assert client.get("/api/network/clock").json()["synchronized"] is False
    assert client.post("/api/network/clock", json={"epoch": 1800000000}).status_code == 200
    assert manager.system_clock.written == 1800000000
    assert client.post("/api/network/clock", json={"epoch": 5}).status_code == 409
    assert client.post("/api/network/clock", json={}).status_code == 503, "No GPS receiver"

    async def fix():
        return {"time": "2027-01-15T08:00:00.000Z"}
    monkeypatch.setattr("astroapp.astronomy.gps_fix", fix)
    assert client.post("/api/network/clock", json={}).status_code == 200
    assert manager.system_clock.written == 1800000000
    monkeypatch.setattr("astroapp.acquisition.coordinator.mount_job", "manual-goto")
    assert client.post("/api/network/clock", json={"epoch": 1800000100}).status_code == 409
    monkeypatch.setattr("astroapp.acquisition.coordinator.mount_job", None)
    manager.system_clock.internet = True
    assert client.post("/api/network/clock", json={"epoch": 1800000100}).status_code == 409
    assert manager.system_clock.written == 1800000000


def test_vpn_returns_a_sign_in_link(client, rig):
    client.post("/api/login", json={"password": "test-password-long-enough"})
    assert client.post("/api/network/vpn/connect").json()["url"].startswith("https://login.tailscale.com/")
    rig[0].vpn.state = "Running"
    assert client.get("/api/network/vpn").json()["addresses"] == ["100.64.0.7"]
    assert client.post("/api/network/vpn/disconnect").json()["state"] == "Stopped"
    assert client.post("/api/network/vpn/other").status_code == 404


def test_api_without_the_service(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    monkeypatch.setenv("ASTROAPP_NETWORK_SOCKET", str(tmp_path/"missing.sock"))
    with TestClient(app) as client:
        initialize_admin("test-password-long-enough")
        client.post("/api/login", json={"password": "test-password-long-enough"})
        assert client.get("/api/network").json() == {
            "available": False, "reason": "The network service is not running on the server"}
        assert client.post("/api/network/hotspot/start").status_code == 503
