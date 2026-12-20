import io
import numpy as np
import pytest
from astropy.io import fits
from astroapp import local_indi


def test_local_adapter_rejects_nonlocal_endpoints():
    for endpoint in ("indi://192.168.0.20:7624","http://127.0.0.1:11111"):
        with pytest.raises(ValueError,match="Only the local"):
            local_indi.service(endpoint)


def test_decode_indi_fits_preserves_unsigned_pixels():
    array=np.array([[1,32769],[2,65535]],dtype=np.uint16)
    payload=io.BytesIO()
    fits.writeto(payload,array)
    assert np.array_equal(local_indi.decode_fits(payload.getvalue(),2,2),array)
    with pytest.raises(ValueError,match="dimensions"):
        local_indi.decode_fits(payload.getvalue(),3,2)


def test_cooler_reads_telemetry_even_when_driver_max_is_one():
    from astroapp.local_indi import cooler_power

    class Power(dict):
        enable = True
        state = "Busy"

    assert cooler_power({"CCD_COOLER_POWER": Power(CCD_COOLER_VALUE="63")}) == 63
    assert cooler_power({"CCD_COOLER_POWER": Power(CCD_COOLER_VALUE="0")}) == 0


@pytest.mark.parametrize("slots", [5, 7, 8])
def test_filter_rename_uses_driver_slot_members(monkeypatch, slots):
    import asyncio

    class NameVector(dict):
        enable = True
        perm = "rw"
        state = "Ok"
        vectortype = "TextVector"

    names = NameVector({f"FILTER_SLOT_NAME_{slot}": f"Filter {slot}" for slot in range(1, slots+1)})
    device = {"FILTER_NAME": names}
    sent = []

    async def send_new_vector(device_name, field, members):
        sent.append((device_name, field, members))
        names.update(members)

    from types import SimpleNamespace
    class Device(dict):
        devicename = "Wheel"

    backend = SimpleNamespace(send_newVector=send_new_vector)
    monkeypatch.setattr(local_indi, "selected", lambda *args: (backend, Device(device), "filterwheel", "names"))
    monkeypatch.setattr(local_indi, "service", lambda url: backend)
    proposed = ["Luminance", *list(names.values())[1:]]
    asyncio.run(local_indi.put(local_indi.URL, "/devices/filterwheel/1/names", Names=proposed))
    assert sent == [("Wheel", "FILTER_NAME", dict(zip(names.keys(), proposed)))]
    with pytest.raises(ValueError, match=f"reports {slots} slots"):
        asyncio.run(local_indi.put(local_indi.URL, "/devices/filterwheel/1/names", Names=proposed[:-1]))
    assert len(sent) == 1


def test_guiding_rates_follow_driver_grid_and_shared_axis_limits():
    from types import SimpleNamespace

    class GuideVector(dict):
        def member(self, key):
            return limits[key]

    limits = {"RATE": SimpleNamespace(min=".1", max=".9", step=".1")}
    assert local_indi.guiding_rates(GuideVector(RATE=".5")) == (
        [.1, .2, .3, .4, .5, .6, .7, .8, .9], .5
    )

    limits = {
        "WE": SimpleNamespace(min=".25", max="1", step=".25"),
        "NS": SimpleNamespace(min=".5", max="1", step=".5"),
    }
    assert local_indi.guiding_rates(GuideVector(WE=".25", NS=".5")) == ([.5, 1], None)


def test_reconnect_temperature_ignores_placeholder_but_accepts_measured_zero():
    import asyncio
    from collections import UserDict

    class TemperatureEvent(UserDict):
        devicename = "Camera"
        vectorname = "CCD_TEMPERATURE"

        def __init__(self, eventtype, value):
            super().__init__({"CCD_TEMPERATURE_VALUE": value})
            self.eventtype = eventtype

    async def exercise():
        client = local_indi.Client()
        await client.rxevent(TemperatureEvent("Define", "0"))
        assert not client.sensor_temperatures
        await client.rxevent(TemperatureEvent("Set", "23.4"))
        await client.rxevent(TemperatureEvent("Define", "0"))
        assert client.sensor_temperatures["Camera"] == 23.4
        await client.rxevent(TemperatureEvent("Delete", "0"))
        assert not client.sensor_temperatures
        await client.rxevent(TemperatureEvent("Set", "0"))
        assert client.sensor_temperatures["Camera"] == 0

    asyncio.run(exercise())


def test_power_box_uses_reported_ports_voltage_and_state_save(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    class Property(dict):
        enable = True
        perm = "rw"
        state = "Ok"
        vectortype = "SwitchVector"

        def member(self, key):
            return SimpleNamespace(label=key)

    class Device(dict):
        devicename = "Terrans PowerBoxGo V2"

    device = Device(
        CONNECTION=Property(CONNECT="On", DISCONNECT="Off"),
        POWER_CHANNELS=Property(POWER_CHANNEL_1="On", POWER_CHANNEL_2="Off"),
        USB_PORTS=Property(USB_PORT_1="Off", USB_PORT_2="Off", USB_PORT_3="On"),
        STATE_SAVE=Property(SAVE_STATE="Off", DISABLE_SAVE="On"),
        POWER_SENSORS=Property(SENSOR_VOLTAGE="12.3"),
    )
    updates, alerts = {}, {}
    commands = []

    async def send(name, field, members):
        commands.append((field, list(members.items())))
        device[field].update(members)
        updates[name, field] = updates.get((name, field), 0) + 1

    async def send_bank(message):
        field = message.attrib["name"]
        name = message.attrib["device"]
        key = (name, field)
        members = {element.attrib["name"]: element.text for element in message}
        commands.append((field, list(members.items())))
        device[field].state = "Alert"
        alerts[key] = updates[key] = updates.get(key, 0) + 1

        async def readback():
            await asyncio.sleep(.02)
            device[field].update(members)
            updates[key] += 1

        asyncio.create_task(readback())

    backend = SimpleNamespace(power_updates=updates, power_alerts=alerts, send_newVector=send, send=send_bank)
    monkeypatch.setattr(local_indi, "service", lambda _: backend)
    assert local_indi.power_status(device, backend)["voltage"] == 12.3
    assert len(local_indi.power_status(device, backend)["channels"]) == 5
    device["USB_PORTS"].state = device["POWER_CHANNELS"].state = "Idle"
    assert all(port["enabled"] is None for port in local_indi.power_status(device, backend)["channels"])
    with pytest.raises(ValueError, match="has not confirmed USB"):
        asyncio.run(local_indi.set_power_states(backend, device, [("usb", "USB_PORT_1", True)]))
    assert commands == []
    updates[device.devicename, "USB_PORTS"] = 1
    asyncio.run(local_indi.set_power_states(backend, device, [
        ("usb", "USB_PORT_1", True), ("usb", "USB_PORT_2", True), ("restore", "", True),
    ]))
    assert commands == [("USB_PORTS", [("USB_PORT_1", "On"), ("USB_PORT_2", "On"), ("USB_PORT_3", "On")]),
                        ("STATE_SAVE", [("SAVE_STATE", "On"), ("DISABLE_SAVE", "Off")])]
    assert local_indi.power_status(device, backend)["restore"]
    with pytest.raises(local_indi.Unsupported):
        asyncio.run(local_indi.set_power_states(backend, device, [("dc", "POWER_CHANNEL_99", False)]))


@pytest.mark.parametrize("usb_reset", [False, True])
def test_patched_terrans_targets_only_named_outlets(monkeypatch, usb_reset):
    import asyncio
    from types import SimpleNamespace

    class Property(dict):
        enable = True
        perm = "rw"
        state = "Alert"

    class Device(dict):
        devicename = "TerransPowerBoxGoV2"

    device = Device(CONNECTION=Property(CONNECT="On", DISCONNECT="Off"),
                    DRIVER_INFO=Property(DRIVER_VERSION="1.3"),
                    USB_PORTS=Property(USB_PORT_1="Off", USB_PORT_2="Off"))
    device["CONNECTION"].state = "Ok"
    key = (device.devicename, "USB_PORTS")

    async def send(message):
        assert [(member.attrib["name"], member.text) for member in message] == [("USB_PORT_2", "On")]
        device["USB_PORTS"]["USB_PORT_2"] = "On"
        device["USB_PORTS"].state = "Ok"
        backend.power_updates[key] = 1

    backend = SimpleNamespace(power_updates={}, power_alerts={}, send=send)
    async def settle(seconds):
        assert seconds == 1
        if usb_reset:
            device["USB_PORTS"]["USB_PORT_2"] = "Off"

    monkeypatch.setattr(local_indi, "service", lambda _: backend)
    monkeypatch.setattr(local_indi.asyncio, "sleep", settle)
    changes = [("usb", "USB_PORT_2", True)]
    if usb_reset:
        with pytest.raises(ValueError, match="did not retain"):
            asyncio.run(local_indi.set_power_states(backend, device, changes))
    else:
        asyncio.run(local_indi.set_power_states(backend, device, changes))
    assert device["USB_PORTS"]["USB_PORT_1"] == "Off"


def test_wanderer_pro_v3_independent_outlet_confirmation(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    class Property(dict):
        enable = True
        perm = "rw"
        state = "Ok"
        vectortype = "SwitchVector"

    class Device(dict):
        devicename = "WandererBox Pro V3"

    device = Device({
        "DRIVER_INFO": Property(DRIVER_INTERFACE="32768"),
        "CONNECTION": Property(CONNECT="On", DISCONNECT="Off"),
        "DC3-4": Property(INDI_ENABLED="On", INDI_DISABLED="Off"),
        "USB3.0_2": Property(INDI_ENABLED="On", INDI_DISABLED="Off"),
        "USB2.0_1-3": Property(INDI_ENABLED="On", INDI_DISABLED="Off"),
        "POWER_Monitor": Property(VOLTAGE="12.4", TOTAL_CURRENT="1.2"),
    })
    updates, alerts = {}, {}
    readback = False

    async def send(name, field, members):
        assert field == "USB2.0_1-3"
        device[field].update(members)
        updates[name, field] = 1
        async def poll_device():
            nonlocal readback
            await asyncio.sleep(.02)
            updates[name, "POWER_Monitor"] = 1
            device[field].state = "Idle"
            updates[name, field] = 2
            readback = True
        asyncio.create_task(poll_device())

    backend = SimpleNamespace(power_updates=updates, power_alerts=alerts, send_newVector=send)
    monkeypatch.setattr(local_indi, "service", lambda _: backend)
    assert "switch" in local_indi.kinds(device)
    assert local_indi.power_status(device, backend)["voltage"] == 12.4
    assert local_indi.power_status(device, backend)["restore"] is None
    for field in ("DC3-4", "USB3.0_2"):
        updates[device.devicename, field] = 1
    asyncio.run(local_indi.set_power_states(backend, device, [("usb", "USB2.0_1-3", False)]))
    assert readback
    assert {p["id"]: p["enabled"] for p in local_indi.power_status(device, backend)["channels"]} == {
        "DC3-4": True, "USB3.0_2": True, "USB2.0_1-3": False,
    }


def test_tracking_switch_can_confirm_with_busy_state(monkeypatch):
    import asyncio

    class Tracking(dict):
        enable = True
        state = "Idle"

    tracking = Tracking(TRACK_ON="Off", TRACK_OFF="On")
    device = {"TELESCOPE_TRACK_STATE": tracking}
    backend = object()

    async def send(client, device, field, values, wait=True):
        assert not wait
        assert values == {"TRACK_ON": "On"}
        tracking.update(TRACK_ON="On", TRACK_OFF="Off")
        tracking.state = "Busy"

    monkeypatch.setattr(local_indi, "selected", lambda *args: (backend, device, "telescope", "tracking"))
    monkeypatch.setattr(local_indi, "service", lambda url: backend)
    monkeypatch.setattr(local_indi, "send", send)
    asyncio.run(local_indi.put(local_indi.URL, "/devices/telescope/3/tracking", Tracking=True))
    assert tracking["TRACK_ON"] == "On"


@pytest.mark.parametrize(("pier", "choice"), [(0, "2"), (1, "1")])
def test_onstep_applies_and_restores_preferred_pier_side(monkeypatch, pier, choice):
    import asyncio

    class Mount(dict):
        devicename = "LX200 OnStep"

    class Switch(dict):
        enable = True
        perm = "rw"
        state = "Ok"

    preference = Switch({"1": "Off", "2": "Off", "3": "On"})
    device = Mount({"Preferred Pier Side": preference})
    backend = object()
    changes = []

    async def read(*args):
        return pier

    async def send(client, mount, field, values, wait):
        preference.update(values)
        changes.append(next(key for key, value in values.items() if value == "On"))

    monkeypatch.setattr(local_indi, "selected", lambda *args: (backend, device, "telescope", "connected"))
    monkeypatch.setattr(local_indi, "service", lambda url: backend)
    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "send", send)

    async def blocked_slew():
        async with local_indi.same_pier_slew(local_indi.URL, "/devices/telescope/3/", pier):
            assert preference[choice] == "On"
            raise ValueError("Slew rejected by firmware")

    with pytest.raises(ValueError, match="Slew rejected"):
        asyncio.run(blocked_slew())
    assert changes == [choice, "3"]


def test_mount_connect_sends_profile_coordinates_and_current_time(tmp_path, monkeypatch):
    import asyncio
    from datetime import datetime, timezone
    from astroapp.database import connection, migrate

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "test.sqlite"))
    migrate()
    with connection() as db:
        db.execute("INSERT INTO app_metadata VALUES('mount_clock_zone',?)",
                   ('{"timezone":"America/Costa_Rica","apply_dst":true}',))

    class Vector(dict):
        enable = True
        perm = "rw"

    class Mount(dict):
        devicename = "Test mount"

    device = Mount(GEOGRAPHIC_COORD=Vector(LAT=0, LONG=0), TIME_UTC=Vector(UTC="", OFFSET=""))
    calls = []

    async def change(backend, selected, kind, status):
        calls.append(("connection", kind, status))

    async def location(backend, selected, coordinates, latitude, longitude, elevation):
        calls.append(("location", latitude, longitude, elevation))

    async def clock(backend, selected, utc, offset):
        instant = datetime.fromisoformat(utc).replace(tzinfo=timezone.utc)
        assert abs((datetime.now(timezone.utc) - instant).total_seconds()) < 5
        calls.append(("clock", offset))

    async def connect():
        from types import SimpleNamespace
        backend = SimpleNamespace(connection_lock=asyncio.Lock())
        monkeypatch.setattr(local_indi, "selected", lambda *_: (backend, device, "telescope", "connected"))
        await local_indi.put(local_indi.URL, "/devices/telescope/1/connected", Connected=True,
                             Location={"latitude": 10, "longitude": -84, "elevation": 1200})

    monkeypatch.setattr(local_indi, "change_connection", change)
    monkeypatch.setattr(local_indi, "set_mount_location", location)
    monkeypatch.setattr(local_indi, "set_mount_clock", clock)
    asyncio.run(connect())
    assert calls == [("connection", "telescope", True), ("clock", -6), ("location", 10, -84, 1200)]


@pytest.mark.parametrize(("replies", "expected"), [
    ({b":GVP#": rb"On-Step#"}, ("LX200 OnStep", 19200)),
    ({b":03#": rb"F291#", b":00#": rb"P450#"}, ("MyFocuserPro2", 19200)),
    ({b">VR#": b"*TPGNNN#"}, ("TerransPowerBoxGoV2", 9600)),
    ({None: rb"ZXWBProV3A123A"}, ("WandererBox Pro V3", 19200)),
    ({b":GVP#": rb"LX200#", b":03#": rb"F291#"}, None),
])
def test_serial_identification_requires_device_specific_replies(monkeypatch, replies, expected):
    import os
    import pty
    import re
    from astroapp import serial_discovery

    master, slave = pty.openpty()
    try:
        monkeypatch.setattr(serial_discovery, "query", lambda fd, command, pattern:
                            bool(re.search(pattern, replies.get(command, b""), re.IGNORECASE)))
        monkeypatch.setattr(serial_discovery, "read_reply", lambda fd, pattern, seconds:
                            bool(re.search(pattern, replies.get(None, b""), re.IGNORECASE)))
        assert serial_discovery.probe(os.ttyname(slave)) == expected
        with pytest.raises(BlockingIOError):
            serial_discovery.identify(os.ttyname(slave))
    finally:
        os.close(slave)
        os.close(master)


def test_camera_antidew_numeric_and_switch_are_independent(monkeypatch,tmp_path):
    import asyncio
    from types import SimpleNamespace
    from astroapp.database import migrate
    monkeypatch.setenv("ASTROAPP_DB",str(tmp_path/"heater.sqlite"))
    migrate()

    class Property(dict):
        enable=True
        perm="rw"
        state="Ok"
        def member(self,key):
            return SimpleNamespace(min=0,max=100,step=1,label=key)
    class Device(dict):
        devicename="Camera"

    numeric=Property(LensHeaterPowerPerc="10",Gain="125")
    numeric.vectortype="NumberVector"
    device=Device(CCD_CONTROLS=numeric)
    async def set_vector(name,field,members):
        device[field].update(members)
    backend=SimpleNamespace(send_newVector=set_vector)
    monkeypatch.setattr(local_indi,"selected",lambda *_:(backend,device,"camera","antidew"))
    monkeypatch.setattr(local_indi,"service",lambda *_:backend)
    assert local_indi.antidew_enabled(device)
    asyncio.run(local_indi.put(local_indi.URL,"/devices/camera/1/antidew",Enabled=False))
    assert not local_indi.antidew_enabled(device)
    asyncio.run(local_indi.put(local_indi.URL,"/devices/camera/1/antidew",Enabled=True))
    assert float(numeric["LensHeaterPowerPerc"])==10
    assert local_indi.antidew_enabled(device)
    assert numeric["Gain"]=="125"
    asyncio.run(local_indi.put(local_indi.URL,"/devices/camera/1/antidew",Enabled=False))
    assert not local_indi.antidew_enabled(device)
    switch=Property(HEATER_ON="Off",HEATER_OFF="On")
    switch.vectortype="SwitchVector"
    device.clear()
    device["CCD_DEW_HEATER"]=switch
    asyncio.run(local_indi.put(local_indi.URL,"/devices/camera/1/antidew",Enabled=True))
    assert local_indi.antidew_enabled(device)
    assert switch["HEATER_OFF"]=="Off"


def test_onstep_home_status_and_position_fallback():
    from astroapp import local_indi
    class Property(dict):
        enable = True
    device = {"OnStep Status": Property(Park="At Home and UnParked")}
    assert local_indi.onstep_at_home(device)
    device["OnStep Status"]["Park"] = "UnParked"
    assert not local_indi.onstep_at_home(device)
    assert local_indi.home_position_matches((11.999,30),(-11.999,30.01))
    assert not local_indi.home_position_matches((0,30),(1,30))


@pytest.mark.parametrize("baud",[9600,115200])
def test_eqmod_serial_identification_checks_both_axes_at_the_correct_baud(monkeypatch,baud):
    import os,pty,re,termios
    from astroapp import serial_discovery

    master,slave=pty.openpty()
    replies=[]
    def query(fd,command,pattern):
        speed=termios.tcgetattr(fd)[4]
        if speed == getattr(termios,f"B{baud}") and command in (b":e1\r",b":e2\r"):
            replies.append(command)
            return bool(re.search(pattern,b"=032723\r",re.IGNORECASE))
        return False
    try:
        monkeypatch.setattr(serial_discovery,"query",query)
        monkeypatch.setattr(serial_discovery,"read_reply",lambda *args:False)
        assert serial_discovery.probe(os.ttyname(slave))==("EQMod Mount",baud)
        assert replies==[b":e1\r",b":e2\r"]
    finally:
        os.close(slave)
        os.close(master)


def test_terrans_identification_retries_initial_missed_response(monkeypatch):
    import os,pty,re
    from astroapp import serial_discovery

    master,slave=pty.openpty()
    attempts=[]
    def query(fd,command,pattern):
        if command!=b">VR#":
            return False
        attempts.append(command)
        return len(attempts)>1 and bool(re.search(pattern,b"*TPGNNN#"))
    try:
        monkeypatch.setattr(serial_discovery,"query",query)
        monkeypatch.setattr(serial_discovery,"read_reply",lambda *args:False)
        assert serial_discovery.probe(os.ttyname(slave))==("TerransPowerBoxGoV2",9600)
        assert len(attempts)==2
    finally:
        os.close(slave)
        os.close(master)
