"""Single loopback INDI client for the USB and serial drivers."""
import asyncio
import io
import json
import logging
import math
import os
import re
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from astropy.io import fits
from indipyclient import IPyClient, getfloat

from .database import connection
from .indi_stream import Frames

URL = "indi://127.0.0.1:7624"
INTERFACES = {1:"telescope", 2:"camera", 8:"focuser",16:"filterwheel",128:"safetymonitor",4096:"rotator", 1 << 18:"switch"}
from . import diagnostic_trace, dslr, serial_discovery

PRIMARY = {"camera":"CCD_EXPOSURE","focuser":"ABS_FOCUS_POSITION","filterwheel":"FILTER_SLOT","rotator":"ABS_ROTATOR_ANGLE","telescope":"EQUATORIAL_EOD_COORD","safetymonitor":"WEATHER_STATUS","switch":"POWER_CHANNELS"}


class Unsupported(ValueError):
    pass


class Client(IPyClient):
    def __init__(self):
        super().__init__(indihost="127.0.0.1",indiport=7624)
        self.images = {}
        self.pending = set()
        self.cooler_updates = {}
        self.guide_updates = {}
        self.slew_updates = {}
        self.home_updates = {}
        self.onstep_status_updates = {}
        self.home_positions = {}
        self.motion_updates = {}
        self.connection_lock = asyncio.Lock()
        self.serial_sessions = {}
        self.sensor_temperatures = {}
        self.power_updates = {}
        self.power_alerts = {}

    async def _run_rx(self):
        # indipyclient uses one XML document for the entire connection.
        # Handle malformed driver messages individually and keep its event dispatcher.
        frames = Frames()
        while self.connected and not self._stop:
            if not (data := await self._reader.read(65536)):
                raise ConnectionError("INDI closed the connection")
            self.tx_timer = None
            self.idle_timer = time.time()
            for frame in frames.feed(data):
                try:
                    element = ET.fromstring(frame)
                except ET.ParseError as exc:
                    logging.getLogger(__name__).warning("Discarded invalid INDI XML: %s", exc)
                    continue
                await self._rxhandler(element)

    async def rxevent(self,event):
        if event.eventtype in ("ConnectionLost", "ConnectionMade"):
            diagnostic_trace.record("indi", event.eventtype)
        if event.eventtype == "Set" and event.vectorname in POWER_FIELDS:
            key = (event.devicename, event.vectorname)
            self.power_updates[key] = self.power_updates.get(key, 0) + 1
            if event.state == "Alert":
                self.power_alerts.setdefault(key, self.power_updates[key])
        if event.eventtype == "Delete" or (
            event.eventtype == "Set" and event.vectorname == "CONNECTION" and event.get("DISCONNECT") == "On"
        ):
            for key in tuple(self.power_updates):
                if key[0] == event.devicename and (event.vectorname in (None, "CONNECTION", key[1])):
                    self.power_updates.pop(key, None)
                    self.power_alerts.pop(key, None)
        if event.eventtype == "ConnectionLost":
            self.power_updates.clear()
            self.power_alerts.clear()
            self.sensor_temperatures.clear()
            self.home_positions.clear()
            self.images.clear()
            self.pending.clear()
        if event.eventtype == "Delete" and event.vectorname in (None, "CCD_TEMPERATURE"):
            self.sensor_temperatures.pop(event.devicename, None)
        if event.eventtype == "Set" and event.vectorname == "CONNECTION" and event.get("DISCONNECT") == "On":
            self.sensor_temperatures.pop(event.devicename, None)
            self.home_positions.pop(event.devicename,None)
        if event.vectorname == "CCD_TEMPERATURE" and event.eventtype in ("Define", "Set"):
            for raw in event.values():
                with suppress(ValueError, TypeError):
                    temperature = getfloat(raw)
                    # Initial INDI definitions may contain a zero placeholder.
                    if math.isfinite(temperature) and (event.eventtype == "Set" or temperature != 0):
                        self.sensor_temperatures[event.devicename] = temperature
                break
        if event.eventtype == "Set" and event.vectorname in ("CCD_TEMPERATURE","CCD_COOLER"):
            key = (event.devicename,event.vectorname)
            self.cooler_updates[key] = self.cooler_updates.get(key,0)+1
        if event.eventtype == "Set" and event.vectorname in ("TELESCOPE_TIMED_GUIDE_NS","TELESCOPE_TIMED_GUIDE_WE"):
            key = (event.devicename,event.vectorname)
            self.guide_updates[key] = self.guide_updates.get(key,0)+1
        if event.eventtype=="Set" and event.vectorname=="EQUATORIAL_EOD_COORD":
            count,_ = self.slew_updates.get(event.devicename,(0,None))
            self.slew_updates[event.devicename]=(count+1,event.state)
        if event.eventtype == "Set" and event.vectorname in ("TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE"):
            key = (event.devicename, event.vectorname)
            self.motion_updates[key] = self.motion_updates.get(key, 0) + 1
        if event.eventtype == "Set" and event.vectorname == "TELESCOPE_HOME":
            self.home_updates[event.devicename] = self.home_updates.get(event.devicename, 0) + 1
        if event.eventtype == "Set" and event.vectorname == "OnStep Status":
            self.onstep_status_updates[event.devicename] = self.onstep_status_updates.get(event.devicename,0)+1
        if event.eventtype == "SetBLOB" and event.devicename in self.pending and event.vectorname == "CCD1":
            for name, value in event.items():
                if event.sizeformat[name][1].lower() == ".fits" and len(value) <= 256*1024**2:
                    self.images[event.devicename] = value
                    self.pending.discard(event.devicename)
                    break


client = None


async def run():
    global client
    client = Client()
    try:
        await client.asyncrun()
    finally:
        client = None


def service(url):
    if url != URL:
        raise ValueError("Only the local INDI device service is supported")
    if client is None or not client.connected:
        raise ValueError("Local INDI device service is unavailable")
    return client


def vector(device,field):
    result=device.get(field)
    if result is None or not result.enable:
        raise Unsupported(f"Driver does not report {field}")
    return result


def value(device,field,member=None):
    result=vector(device,field)
    key=member or next(iter(result))
    if key not in result:
        raise Unsupported(f"Driver does not report {field}/{key}")
    return result[key]


def number(device,field,member=None):
    result=getfloat(value(device,field,member))
    if not math.isfinite(result):
        raise ValueError(f"{field} is not finite")
    return result


def enabled(device,field,member):
    return value(device,field,member)=="On"


def kind_is_powerbox(device):
    return getattr(device, "devicename", None) in ("TerransPowerBoxGoV2", "WandererBox Pro V3")


def kinds(device):
    try:
        flags=int(value(device,"DRIVER_INFO","DRIVER_INTERFACE"))
        supported = [kind for mask,kind in INTERFACES.items() if flags&mask]
    except (ValueError,TypeError):
        supported = [kind for kind,field in PRIMARY.items() if field in device and device[field].enable]
    if kind_is_powerbox(device) and "switch" not in supported:
        supported.append("switch")
    return supported


def display_name(name):
    return "Gemini EAF Pro" if name == "MyFocuserPro2" else name


def device_connected(device):
    try:
        return (vector(device, "CONNECTION").state in ("Ok", "Idle") and enabled(device, "CONNECTION", "CONNECT")
                and not enabled(device, "CONNECTION", "DISCONNECT"))
    except (Unsupported, KeyError):
        return False


async def devices(url):
    backend=service(url)
    found=[]
    with connection() as db:
        for name,device in backend.items():
            if not device.enable:
                continue
            for kind in kinds(device):
                if kind=="telescope" and device_connected(device) and hasattr(backend,"home_positions") and name not in backend.home_positions:
                    with suppress(ValueError,KeyError):
                        if vector(device,"EQUATORIAL_EOD_COORD").state!="Busy":
                            backend.home_positions[name]=mount_home_position(device)
                db.execute("INSERT OR IGNORE INTO indi_devices(name,kind) VALUES(?,?)",(name,kind))
                ident=db.execute("SELECT id FROM indi_devices WHERE name=? AND kind=?",(name,kind)).fetchone()[0]
                cooling = {}
                if kind == "camera":
                    cooling = {"CanSetTemperature": can_set_temperature(device),
                               "CanSwitchCooler": can_switch_cooler(device)}
                serial = {}
                with suppress(Unsupported, KeyError, ValueError):
                    baud = next((key for key,val in vector(device,"DEVICE_BAUD_RATE").items() if val=="On"),None)
                    if baud is not None:
                        serial["SerialBaud"] = int(baud.removeprefix("BAUD_"))
                found.append({**serial, **cooling, "DeviceName":display_name(name), "DSLR": kind == "camera" and dslr.is_dslr(name),"DeviceType":kind,"DeviceNumber":ident,"Connected":device_connected(device),
                              "SerialConfigurable":"DEVICE_PORT" in device and device["DEVICE_PORT"].enable,
                              "UniqueID":str(uuid.uuid5(uuid.NAMESPACE_URL,f"local-indi/{kind}/{name}"))})
    return found


async def disconnect_devices(url, available=None):
    available = await devices(url) if available is None else available
    errors = {}
    disconnected = 0
    attempted = set()
    for entry in available:
        if not entry["Connected"]:
            continue
        label = entry["DeviceName"]
        path = f"/devices/{entry['DeviceType']}/{entry['DeviceNumber']}/connected"
        try:
            _, device, _, _ = selected(url, path)
            if device.devicename in attempted:
                continue
            attempted.add(device.devicename)
            if await get(url, path) is True:
                await put(url, path, Connected=False)
            if await get(url, path) is not False:
                raise ValueError("Driver did not verify disconnection")
            disconnected += 1
        except ValueError as exc:
            errors[label] = str(exc)
    return {"disconnected": disconnected, "errors": errors}


def serial_inventory():
    """Group the current udev links by their actual USB serial endpoint."""
    ports = {}
    for directory in ("/dev/serial/by-id", "/dev/serial/by-path"):
        for link in sorted(Path(directory).glob("*")):
            if link.exists():
                real = str(link.resolve())
                if real.startswith(("/dev/ttyUSB", "/dev/ttyACM")):
                    ports.setdefault(real, []).append(str(link))
    return ports


def usb_parent(port):
    tty = Path(port).resolve().name
    sys_device = Path(f"/sys/class/tty/{tty}/device").resolve()
    return next((parent for parent in sys_device.parents if (parent / "idVendor").is_file()), None)


def usb_session(port):
    if port and (parent := usb_parent(port)):
        with suppress(OSError):
            return str(parent), (parent / "busnum").read_text(), (parent / "devnum").read_text()
    return None


def matching_serial_session(backend, device, port):
    previous = backend.serial_sessions.get(device.devicename)
    return previous is None or previous == usb_session(port)


def serial_identity(links):
    by_id = next((link for link in links if "/by-id/" in link), "")
    by_path = next((link for link in links if "/by-path/" in link), "")
    # Adapters without a unique USB serial number must stay tied to their socket.
    if by_id and (parent := usb_parent(by_id)):
        with suppress(OSError):
            if (parent / "serial").read_text().strip():
                return by_id
    return f"{by_id}|{by_path}"


def preferred_serial_link(links):
    identity = serial_identity(links)
    return (identity.split("|", 1)[1] or links[0]) if "|" in identity else identity


def serial_device_ports(backend, ports):
    """Match explicit USB model IDs and previously verified driver handshakes."""
    with connection() as db:
        saved = dict(db.execute("SELECT key,value FROM app_metadata WHERE key LIKE 'indi_serial_owner:%'"))
    matches = {}
    explicit_models = {
        "LX200 OnStep": ("onstep",),
        "EQMod Mount": ("skywatcher", "eqmod"),
        "ZWO AM5": ("zwo_systems_zwo_device", "zwo_am5"),
        "MyFocuserPro2": ("myfocuserpro2", "gemini_eaf"),
        "TerransPowerBoxGoV2": ("terrans",),
        "WandererBox Pro V3": ("wandererbox",),
    }
    for real, links in ports.items():
        candidates = [device for device in backend.values() if device.enable and "DEVICE_PORT" in device]
        active = [device.devicename for device in candidates if device_connected(device) and serial_port(device) == real
                  and matching_serial_session(backend, device, real)]
        remembered = saved.get("indi_serial_owner:" + serial_identity(links))
        identity = " ".join(Path(link).name.lower() for link in links if "/by-id/" in link)
        branded = [device.devicename for device in candidates
                   if any(token in identity for token in explicit_models.get(device.devicename, ()))]
        owners = active or ([remembered] if remembered else branded)
        if len(set(owners)) == 1:
            matches.setdefault(owners[0], []).append((real, preferred_serial_link(links)))
    return matches


def remember_serial(backend, device, ports=None):
    ports = serial_inventory() if ports is None else ports
    real = serial_port(device)
    if links := ports.get(real):
        backend.serial_sessions[device.devicename] = usb_session(real)
        with connection() as db:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                       ("indi_serial_owner:" + serial_identity(links), device.devicename))


async def identify_serial_ports(backend, ports):
    active = {serial_port(device) for device in backend.values()
              if device.enable and "DEVICE_PORT" in device and device_connected(device)}
    old = {}
    with connection() as db:
        old.update(db.execute("SELECT key,value FROM app_metadata WHERE key LIKE 'indi_serial_owner:%'"))

    async def identify_port(real, links):
        identity = "indi_serial_owner:" + serial_identity(links)
        if real in active or (identity in old and old[identity] not in serial_discovery.SUPPORTED):
            return None
        session = usb_session(real)
        try:
            result = await asyncio.to_thread(serial_discovery.identify, real)
        except OSError as exc:
            logging.getLogger(__name__).debug("Serial identification for %s: %s", real, exc)
            return None
        if real not in serial_inventory() or session != usb_session(real):
            return None
        return real, identity, result

    identified = await asyncio.gather(*(identify_port(real, links) for real, links in ports.items()))
    baud_rates = {}
    with connection() as db:
        for item in filter(None, identified):
            real, identity, result = item
            if result is None:
                if old.get(identity) in serial_discovery.SUPPORTED:
                    db.execute("DELETE FROM app_metadata WHERE key=?", (identity,))
                continue
            name, baud = result
            if name in backend:
                db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)", (identity, name))
                baud_rates[(real, name)] = baud
    return baud_rates


async def scan_serial_at_startup():
    for _ in range(30):
        if client is not None and client.connected:
            await refresh_devices(URL)
            return
        await asyncio.sleep(.3)



async def present_devices(url, *, rescan=False, only=None):
    backend = service(url)
    if rescan:
        if only is None:
            await backend.send_getProperties()
        elif only:
            with connection() as db:
                targets = {row[1] for row in db.execute("SELECT id,name FROM indi_devices") if row[0] in only}
            for name in sorted(targets):
                await backend.send_getProperties(name)
        if only is None or only:
            await asyncio.sleep(.5)
    entries = await devices(url)
    ports = serial_inventory()
    with connection() as db:
        names = dict(db.execute("SELECT id,name FROM indi_devices"))
    stale = set()
    if rescan:
        for entry in entries:
            name = names[entry["DeviceNumber"]]
            device = backend[name]
            if name in stale or not entry["Connected"] or "DEVICE_PORT" not in device:
                continue
            with suppress(Unsupported):
                if enabled(device, "CONNECTION_MODE", "CONNECTION_TCP"):
                    continue
            real = serial_port(device)
            if real in ports and (matching_serial_session(backend, device, real) or kind_is_powerbox(device)):
                continue
            stale.add(name)
            with suppress(ValueError):
                await put(url, f"/devices/{entry['DeviceType']}/{entry['DeviceNumber']}/connected", Connected=False)
    if stale:
        entries = await devices(url)
    baud_rates = await identify_serial_ports(backend, ports) if rescan else {}
    matches = serial_device_ports(backend, ports)
    output = []
    checked = set()
    for entry in entries:
        number = entry["DeviceNumber"]
        if only is not None and number not in only:
            continue
        name = names[number]
        if name in stale and entry["Connected"]:
            continue
        device = backend[name]
        if "DEVICE_PORT" not in device:
            # The SDK drivers enumerate their USB hardware as INDI devices.
            output.append(entry)
            continue
        if entry["Connected"]:
            with suppress(Unsupported):
                if enabled(device, "CONNECTION_MODE", "CONNECTION_TCP"):
                    output.append(entry)
                    continue
        assigned = matches.get(name, [])
        real = serial_port(device)
        if entry["Connected"] and real in ports and kind_is_powerbox(device):
            if name not in backend.serial_sessions or not matching_serial_session(backend,device,real):
                remember_serial(backend, device, ports)
            output.append({**entry, "Port": preferred_serial_link(ports[real])})
            continue
        if entry["Connected"] and (real not in ports or not matching_serial_session(backend, device, real)):
            stale.add(name)
            continue
        if len(assigned) != 1 and not any(port == real for port, _ in assigned):
            continue
        assigned_real, link = next((item for item in assigned if item[0] == real), assigned[0])
        if rescan and name not in checked:
            checked.add(name)
            if device_connected(device):
                remember_serial(backend, device, ports)
            elif real != assigned_real or value(device, "DEVICE_PORT", "PORT") != link or (assigned_real, name) in baud_rates:
                try:
                    await assign_serial(backend, device, link, baud_rates.get((assigned_real, name)))
                except ValueError as exc:
                    logging.getLogger(__name__).warning("Could not assign %s to %s: %s", name, link, exc)
                    continue
        output.append({**entry, "Port": link})
    return output


async def refresh_devices(url, *, only=None):
    return await present_devices(url, rescan=True, only=only)


def selected(url,path):
    backend=service(url)
    kind,ident,member=path.strip("/").split("/")[-3:]
    with connection() as db:
        row=db.execute("SELECT name FROM indi_devices WHERE id=? AND kind=?",(int(ident),kind)).fetchone()
    device=backend.get(row[0]) if row else None
    if device is None or not device.enable:
        raise ValueError("Local INDI device is no longer available")
    return backend,device,kind,member


def rekey(name):
    return "".join(c for c in name.lower() if c.isalnum())


def iso_choices(device):
    prop = writable_vector(device, "CCD_ISO")
    choices = {}
    for key in prop:
        label = prop.member(key).label
        match = re.fullmatch(r"(?:ISO\s*)?(\d+)", label.strip(), re.IGNORECASE)
        if match:
            choices[int(match[1])] = key
    return prop, choices


def camera_control(device,name):
    for field in (f"CCD_{name.upper()}", "CCD_CONTROLS"):
        if field not in device or not device[field].enable:
            continue
        for member in device[field]:
            if rekey(member) in (name,"ccd"+name,name+"value","ccd"+name+"value"):
                return field,member
    raise Unsupported(f"Driver does not report camera {name}")


async def wait_camera_control(backend, device, name):
    deadline = asyncio.get_running_loop().time() + 8
    await backend.send_getProperties(device.devicename, "CCD_CONTROLS")
    while True:
        try:
            return camera_control(device, name)
        except Unsupported:
            if asyncio.get_running_loop().time() >= deadline:
                raise
            await asyncio.sleep(.15)


async def apply_camera_default(url, number, entry=None):
    from .camera_defaults import camera_equipment
    if entry is None:
        entry = next((entry for entry in await devices(url) if entry["DeviceNumber"] == number), None)
    if entry is None or entry.get("DSLR"):
        return
    _, settings = camera_equipment(entry.get("DeviceName"))
    gain = settings.get("gain")
    if isinstance(gain, (int, float)):
        backend, device, _, _ = selected(url, f"/devices/camera/{number}/gain")
        field, key = await wait_camera_control(backend, device, "gain")
        if getfloat(value(device, field, key)) != gain:
            await send(backend, device, field, {key: gain})


CAMERA_VALUES = {
    "ccdtemperature":("CCD_TEMPERATURE",None),"coolerpower":("CCD_COOLER_POWER",None),
    "numx":("CCD_FRAME","WIDTH"),"numy":("CCD_FRAME","HEIGHT"),"startx":("CCD_FRAME","X"),"starty":("CCD_FRAME","Y"),
    "binx":("CCD_BINNING","HOR_BIN"),"biny":("CCD_BINNING","VER_BIN"),"camerasizex":("CCD_INFO","CCD_MAX_X"),
    "camerasizey":("CCD_INFO","CCD_MAX_Y"),"pixelsizex":("CCD_INFO","CCD_PIXEL_SIZE_X"),"pixelsizey":("CCD_INFO","CCD_PIXEL_SIZE_Y"),
    "bayeroffsetx":("CCD_CFA","CFA_OFFSET_X"),"bayeroffsety":("CCD_CFA","CFA_OFFSET_Y"),
}


def cooler_power(device):
    aliases = {"ccd_cooler_value","cooler_power","cooler_pwm","coolerpower","coolerpowerperc",
               "coolerpowerpercent","coolerpwm","tecpower"}
    normalized = {rekey(key) for key in aliases}
    for field in ("CCD_COOLER_POWER","CCD_COOLER_PWM","COOLER_POWER","CCD_TEC_POWER","CCD_CONTROLS"):
        prop = device.get(field)
        if prop is None or not prop.enable:
            continue
        key = next((name for name in prop if rekey(name) in normalized),None)
        if key is None and field != "CCD_CONTROLS" and len(prop) == 1:
            key = next(iter(prop))
        if key is None:
            continue
        if prop.state == "Alert":
            raise ValueError("Camera driver reports a cooler power telemetry error")
        power = number(device,field,key)
        if 0 <= power <= 100:
            return power
        raise ValueError("Camera reported cooler power outside 0–100%")
    raise Unsupported("Driver does not publish cooler power")


def can_set_temperature(device):
    return not dslr.is_dslr(device.devicename) and bool(writable_vector(device, "CCD_TEMPERATURE"))


def can_switch_cooler(device):
    return not dslr.is_dslr(device.devicename) and {"COOLER_ON", "COOLER_OFF"} <= writable_vector(device, "CCD_COOLER").keys()



# Vendor SDK camera controls are exposed as INDI switches or numbers.
def antidew_control(device):
    aliases = {"antidew", "antidewheater", "antidewheaterpower", "dewheater", "dewheaterpower",
               "windowheater", "windowheaterpower", "heater", "heaterpower", "dewremoval", "dewremovalpower",
               "lensheater", "lensheaterpower", "lensheaterpowerperc", "heaterpowerperc",
               "antidewheaterpowerperc", "dewheaterpowerperc", "windowheaterpowerperc"}
    def normalized(value):
        value = "".join(ch for ch in str(value).lower() if ch.isalnum())
        return value.removeprefix("ccd").removeprefix("poa").removeprefix("asi")
    for field in device:
        prop = writable_vector(device, field)
        if not prop or getattr(prop, "vectortype", "") not in ("NumberVector", "SwitchVector"):
            continue
        field_match = normalized(field) in aliases
        for key in prop:
            label = getattr(prop.member(key), "label", "") if hasattr(prop, "member") else ""
            if prop.vectortype == "NumberVector":
                if normalized(key) not in aliases and normalized(label) not in aliases and not (field_match and len(prop)==1):
                    continue
                descriptor = prop.member(key)
                low, high = getfloat(descriptor.min), getfloat(descriptor.max)
                if low <= 0 < high:
                    return field, key, None, high
            elif field_match:
                on = next((name for name in prop if normalized(name) in {"on","enabled","enable","heateron","dewheateron","antidewon","antidewheateron","indienabled"}), None)
                off = next((name for name in prop if normalized(name) in {"off","disabled","disable","heateroff","dewheateroff","antidewoff","antidewheateroff","indidisabled"}), None)
                if on and off:
                    return field, on, off, None
                if len(prop)==1:
                    return field, key, None, None
            elif normalized(key) in aliases and len(prop)==1:
                return field, key, None, None
    raise Unsupported("Camera driver does not expose a writable anti-dew heater")


def antidew_enabled(device):
    field, key, off, maximum = antidew_control(device)
    prop = vector(device, field)
    if prop.state == "Alert":
        raise ValueError("The camera reports an anti-dew heater error")
    return getfloat(prop[key]) > 0 if maximum is not None else prop[key] == "On"


async def set_antidew(backend, device, enabled, camera_number):
    field, key, off, maximum = antidew_control(device)
    if maximum is not None:
        from .database import connection
        current = getfloat(vector(device,field)[key])
        if bool(current>0)==enabled:
            return
        meta_key=f"antidew_power:{camera_number}"
        with connection() as db:
            if not enabled and current>0:
                db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",(meta_key,str(current)))
            row=db.execute("SELECT value FROM app_metadata WHERE key=?",(meta_key,)).fetchone()
        descriptor=vector(device,field).member(key)
        step=max(1.,getfloat(getattr(descriptor,"step",1)))
        # Preserve the last selected heater level. Use a modest initial
        # output for a percentage control and the on value for a binary one.
        power=float(row[0]) if row else max(step,maximum*.1)
        power=min(maximum,max(step,round(power/step)*step))
        changes = {key:power if enabled else 0}
    elif off:
        changes = {key: "On" if enabled else "Off", off: "Off" if enabled else "On"}
    else:
        changes = {key: "On" if enabled else "Off"}
    await send(backend, device, field, changes, wait=False)
    for _ in range(50):
        if antidew_enabled(device) == enabled:
            return
        await asyncio.sleep(.1)
    raise ValueError("The camera did not confirm the anti-dew heater state")

async def get(url,path,**params):
    backend,device,kind,member=selected(url,path)
    tag=PRIMARY[kind]
    if member=="connected":
        return device_connected(device)
    if kind == "switch" and member == "powerstatus":
        return power_status(device, backend)
    if kind == "switch" and member == "serialport":
        return value(device, "DEVICE_PORT", "PORT")
    if member=="name":return device.devicename
    if member=="interfaceversion":return value(device,"DRIVER_INFO","DRIVER_VERSION")
    if kind=="safetymonitor" and member=="issafe":return vector(device,tag).state=="Ok"
    if kind=="camera":
        if member == "auto_white_balance":
            from .images import preview_white_balance_enabled
            return preview_white_balance_enabled(int(path.split("/")[-2]))
        if member == "antidew":
            return antidew_enabled(device)
        if member == "isochoices" and not dslr.is_dslr(device.devicename):
            return []
        if dslr.is_dslr(device.devicename):
            if member in {"canswitchcooler", "cansetccdtemperature"}:
                return False
            if member in {"gain", "isochoices"}:
                prop, choices = iso_choices(device)
                if member == "isochoices":
                    return sorted(choices)
                return next((iso for iso, key in choices.items() if prop[key] == "On"), None)
        if member=="imageready":return device.devicename in backend.images
        if member=="camerastate":
            status=vector(device,tag).state
            return 5 if status=="Alert" else 2 if status=="Busy" else 0
        if member=="ccdtemperature":
            if not device_connected(device) or device.devicename not in backend.sensor_temperatures:
                raise Unsupported("Waiting for a sensor temperature reading from the connected camera")
            return backend.sensor_temperatures[device.devicename]
        if member=="canswitchcooler":
            return can_switch_cooler(device)
        if member=="coolerpower":
            return cooler_power(device)
        if member in CAMERA_VALUES:
            result=number(device,*CAMERA_VALUES[member])
            if member in ("numx","numy"):
                result /= number(device,"CCD_BINNING","HOR_BIN" if member=="numx" else "VER_BIN")
            return int(result) if member.startswith(("num","start","bin","camera","bayer")) else result
        if member=="maxadu":return 2**int(number(device,"CCD_INFO","CCD_BITSPERPIXEL"))-1
        if member == "gainlimits":
            field, key = camera_control(device, "gain")
            descriptor = vector(device, field).member(key)
            return [getfloat(descriptor.min), getfloat(descriptor.max)]
        if member in ("gain","offset"):return number(device,*camera_control(device,member))
        if member=="canabortexposure":return "CCD_ABORT_EXPOSURE" in device and device["CCD_ABORT_EXPOSURE"].enable
        if member=="cansetccdtemperature":return can_set_temperature(device)
        if member=="cooleron":
            try:
                switch = vector(device,"CCD_COOLER")
                if switch.state == "Alert":
                    raise ValueError("The camera driver reports a cooler error")
                on, off = switch.get("COOLER_ON"), switch.get("COOLER_OFF")
                if on != off and {on,off} == {"On","Off"}:
                    return on == "On"
            except Unsupported:
                pass
            if cooler_power(device) > 0:
                return True
            raise Unsupported("Cooler switch state is not reported; 0% does not establish whether it is enabled")
        if member in ("exposuremin","exposuremax"):
            setting=vector(device,tag).member("CCD_EXPOSURE_VALUE")
            return getfloat(setting.min if member=="exposuremin" else setting.max)
        if member in ("maxbinx","maxbiny"):
            return int(getfloat(vector(device,"CCD_BINNING").member("HOR_BIN" if member=="maxbinx" else "VER_BIN").max))
        if member=="cfapattern":
            pattern=value(device,"CCD_CFA","CFA_TYPE")
            if pattern not in ("RGGB","BGGR","GRBG","GBRG"):
                raise Unsupported("Driver does not report a supported Bayer pattern")
            return pattern
    if kind=="telescope":
        if member=="siteclock":
            site = vector(device,"GEOGRAPHIC_COORD")
            clock = vector(device,"TIME_UTC")
            return {"latitude":getfloat(site["LAT"]),"longitude":getfloat(site["LONG"]),
                    "elevation":getfloat(site.get("ELEV","0")),"utc":clock["UTC"],"offset":getfloat(clock["OFFSET"]),
                    "sampled_at":clock.timestamp.isoformat() if clock.timestamp else None}
        if member=="motioncontrols":return mount_controls(device)
        coordinates={"rightascension":(tag,"RA"),"declination":(tag,"DEC"),
                     "altitude":("HORIZONTAL_COORD","ALT"),"azimuth":("HORIZONTAL_COORD","AZ")}
        if member in coordinates:return number(device,*coordinates[member])
        if member=="canpark":return "TELESCOPE_PARK" in device and device["TELESCOPE_PARK"].enable
        if member=="customtracking":
            return ("TRACK_CUSTOM" in writable_vector(device, "TELESCOPE_TRACK_MODE") and
                    {"TRACK_RATE_RA", "TRACK_RATE_DE"} <= writable_vector(device, "TELESCOPE_TRACK_RATE").keys())
        if member=="tracking":return enabled(device,"TELESCOPE_TRACK_STATE","TRACK_ON")
        if member=="atpark":return vector(device,"TELESCOPE_PARK").state in ("Ok","Idle") and enabled(device,"TELESCOPE_PARK","PARK")
        if member=="parkbusy":return vector(device,"TELESCOPE_PARK").state == "Busy"
        if member=="slewing":return vector(device,tag).state=="Busy"
        if member=="canslewasync":return "ON_COORD_SET" in device and device["ON_COORD_SET"].enable
        if member=="equatorialsystem":return 1
        if member=="alignmentmode":
            vector(device,"TELESCOPE_PIER_SIDE")
            return 2
        if member=="sideofpier":
            east=enabled(device,"TELESCOPE_PIER_SIDE","PIER_EAST")
            west=enabled(device,"TELESCOPE_PIER_SIDE","PIER_WEST")
            return 0 if east and not west else 1 if west and not east else -1
    if kind in ("focuser","filterwheel","rotator"):
        if member=="ismoving":return vector(device,tag).state=="Busy"
        if member=="position":
            if kind=="filterwheel" and vector(device,tag).state=="Busy":return -1
            position=number(device,tag)
            return int(position)-1 if kind=="filterwheel" else position
        if kind=="filterwheel" and member=="names":return list(vector(device,"FILTER_NAME").values())
        if kind=="filterwheel" and member=="filtersettings":
            from .filter_settings import read
            return read(int(path.strip("/").split("/")[-2]), list(vector(device,"FILTER_NAME").values()))
        if kind=="filterwheel" and member=="focusoffsets":
            import json
            with connection() as db:
                row = db.execute("SELECT value FROM app_metadata WHERE key=?", (f"filter_offsets:{path.strip('/').split('/')[-2]}",)).fetchone()
            count = len(vector(device, "FILTER_NAME"))
            offsets = json.loads(row[0]) if row else []
            return (offsets + [0]*count)[:count]
        if kind=="focuser":
            if member=="canstop":return "ABORT" in writable_vector(device, "FOCUS_ABORT_MOTION")
            if member=="absolute":return tag in device and device[tag].enable
            if member=="minstep":
                absolute=vector(device,tag)
                return getfloat(absolute.member(next(iter(absolute))).min)
            if member in ("maxstep","maxincrement"):
                if member=="maxstep":
                    hardware = writable_vector(device,"FOCUS_MAX")
                    if "FOCUS_MAX_VALUE" in hardware:
                        if device.devicename.startswith("ZWO EAF"):
                            # ZWO's readMaxPosition uses EAFGetMaxStep to set the
                            # ABS_FOCUS_POSITION maximum. FOCUS_MAX's displayed
                            # value can retain the INDI default until edited.
                            absolute=vector(device,tag)
                            return getfloat(absolute.member(next(iter(absolute))).max)
                        return number(device,"FOCUS_MAX","FOCUS_MAX_VALUE")
                    ceiling = getfloat(vector(device,tag).member(next(iter(vector(device,tag)))).max)
                    with connection() as db:
                        row = db.execute("SELECT value FROM app_metadata WHERE key=?",("focus_limit:"+device.devicename,)).fetchone()
                    return min(ceiling,float(row[0])) if row else ceiling
                relative = device.get("REL_FOCUS_POSITION")
                if relative is not None and relative.enable and "FOCUS_RELATIVE_POSITION" in relative:
                    maximum = getfloat(relative.member("FOCUS_RELATIVE_POSITION").max)
                    if maximum > 0:
                        return maximum
                absolute = vector(device,tag)
                limits = absolute.member(next(iter(absolute)))
                return getfloat(limits.max) - getfloat(limits.min)
            if member=="temperature":return number(device,"FOCUS_TEMPERATURE")
    raise Unsupported(f"Local {kind} driver does not expose {member}")


async def send(backend,device,field,values,wait=True,*,validate_limits=True):
    property_vector=vector(device,field)
    if property_vector.perm=="ro" or not values.keys()<=property_vector.keys():
        raise Unsupported(f"Driver does not allow updating {field}")
    if property_vector.vectortype=="NumberVector":
        for name,target in values.items():
            descriptor=property_vector.member(name)
            low,high=getfloat(descriptor.min),getfloat(descriptor.max)
            if not math.isfinite(float(target)) or (validate_limits and high>low and not low<=float(target)<=high):
                raise ValueError(f"{field}/{name} value is outside driver limits")
    diagnostic_trace.record("indi", "command", device=device.devicename, property=field)
    await backend.send_newVector(device.devicename,field,members=values)
    if not wait:
        return
    for _ in range(100):
        service(URL)
        if property_vector.state=="Alert":
            diagnostic_trace.record("indi", "rejected", device=device.devicename, property=field)
            raise ValueError(f"INDI rejected the {field} command")
        if property_vector.state in ("Ok","Idle"):
            return
        await asyncio.sleep(.05)
    diagnostic_trace.record("indi", "timeout", device=device.devicename, property=field)
    raise ValueError(f"INDI did not acknowledge {field}")


async def synchronize_mount_clock(backend,device):
    if "TIME_UTC" not in device or not device["TIME_UTC"].enable:
        return
    clock = device["TIME_UTC"]
    if clock.perm=="ro" or not {"UTC","OFFSET"}<=clock.keys():
        return
    now = datetime.now(timezone.utc)
    try:
        stored = datetime.fromisoformat(clock["UTC"]).replace(tzinfo=timezone.utc)
        if abs((now-stored).total_seconds()) < 86400:
            return
    except (TypeError,ValueError):
        pass
    offset = now.astimezone().utcoffset()
    offset_hours = offset.total_seconds()/3600 if offset is not None else 0
    if device.devicename == "LX200 OnStep":
        with suppress(TypeError, ValueError):
            reported_offset = getfloat(clock["OFFSET"])
            if math.isfinite(reported_offset) and -14 <= reported_offset <= 14:
                offset_hours = reported_offset
    await set_mount_clock(backend,device,now.strftime("%Y-%m-%dT%H:%M:%S"),offset_hours)


async def set_mount_clock(backend,device,timestamp,offset_hours):
    clock = vector(device,"TIME_UTC")
    await send(backend,device,"TIME_UTC",{"UTC":timestamp,"OFFSET":str(offset_hours)},wait=False)
    deadline = asyncio.get_running_loop().time()+5
    while True:
        if clock.state=="Alert":
            raise ValueError("The mount rejected its UTC clock update")
        if clock.state!="Busy" and str(clock.get("UTC")).rstrip("Z")==timestamp and abs(getfloat(clock.get("OFFSET"))-offset_hours)<.02:
            return
        if asyncio.get_running_loop().time()>=deadline:
            raise ValueError("The mount did not confirm its UTC clock and timezone offset")
        await asyncio.sleep(.1)


MOTION_DIRECTIONS = {
    "up": ("TELESCOPE_MOTION_NS", "MOTION_NORTH"),
    "down": ("TELESCOPE_MOTION_NS", "MOTION_SOUTH"),
    "left": ("TELESCOPE_MOTION_WE", "MOTION_EAST"),
    "right": ("TELESCOPE_MOTION_WE", "MOTION_WEST"),
}
TRACKING_MODES = {"sidereal": "TRACK_SIDEREAL", "lunar": "TRACK_LUNAR", "solar": "TRACK_SOLAR"}


async def guide_pulse(url, path, pulse, seconds):
    backend, device, _, _ = selected(url, path)
    field, positive, negative = pulse
    tag = vector(device,field)
    if tag.state=="Busy":
        raise ValueError("The mount is still executing a guide pulse")
    member = positive if seconds>0 else negative
    limit = getfloat(tag.member(member).max)
    milliseconds = min(round(abs(seconds)*1000), int(limit)) if limit>0 else round(abs(seconds)*1000)
    if milliseconds < 1:
        return 0
    key = (device.devicename,field)
    updates = backend.guide_updates.get(key,0)
    await send(backend,device,field,{positive:milliseconds if seconds>0 else 0,
                                              negative:milliseconds if seconds<0 else 0},wait=False)
    await asyncio.sleep(milliseconds/1000+.12)
    deadline = time.monotonic()+3
    while time.monotonic()<deadline:
        service(url)
        current=vector(device,field)
        if current.state=="Alert":
            raise ValueError(f"The mount rejected the {field} guide pulse")
        if backend.guide_updates.get(key,0)!=updates and current.state!="Busy":
            break
        await asyncio.sleep(.05)
    else:
        raise ValueError(f"The mount did not confirm completion of {field} after {milliseconds} ms")
    return milliseconds if seconds>0 else -milliseconds


def writable_vector(device, field):
    prop = device.get(field)
    return prop if prop is not None and prop.enable and prop.perm != "ro" else {}


def guiding_rates(guide):
    if not guide:
        return [], None
    limits = [
        tuple(getfloat(getattr(guide.member(key), attribute)) for attribute in ("min", "max", "step"))
        for key in guide
    ]
    if any(not all(map(math.isfinite, limit)) for limit in limits):
        return [], None
    lower, upper, step = limits[0]
    if step > 0 and 0 <= (upper - lower) / step <= 100:
        candidates = (round(lower + index * step, 8) for index in range(math.floor((upper-lower)/step + 1e-7)+1))
    else:
        candidates = sorted({.25, .5, .75, 1.0, *(getfloat(guide[key]) for key in guide)})
    choices = [rate for rate in candidates if rate >= 0 and all(
        low - 1e-7 <= rate <= high + 1e-7 and
        (increment <= 0 or abs((rate-low)/increment - round((rate-low)/increment)) < 1e-6)
        for low, high, increment in limits
    )]
    current = next((rate for rate in choices if all(abs(getfloat(guide[key])-rate) < 1e-7 for key in guide)), None)
    return choices, current


ONSTEP_GUIDE_SWITCHES = {.25: "0", .5: "1", 1.0: "2"}


@asynccontextmanager
async def same_pier_slew(url, path, pier):
    _, device, _, _ = selected(url, path + "connected")
    if pier is None or device.devicename != "LX200 OnStep":
        yield
        return

    field = "Preferred Pier Side"
    backend = service(url)
    switches = writable_vector(device, field)
    choice = {0: "2", 1: "1"}[pier]
    previous = [key for key in ("1", "2", "3") if switches.get(key) == "On"]
    if choice not in switches or len(previous) != 1:
        raise Unsupported("OnStep did not report a writable pier-side preference. No calibration slew was sent.")

    async def select_pier(key):
        await send(backend, device, field, {name: "On" if name == key else "Off" for name in switches}, wait=False)
        await confirm_mount_setting(url, device, field, lambda current:
                                    current.state == "Ok" and current.get(key) == "On")

    if await get(url, path + "sideofpier") != pier:
        raise ValueError("OnStep's reported side of pier changed before calibration. No slew was sent.")
    changed = previous[0] != choice or switches.state != "Ok"
    try:
        if changed:
            await select_pier(choice)
        if await get(url, path + "sideofpier") != pier:
            raise ValueError("OnStep's reported side of pier changed before calibration. No slew was sent.")
        yield
    finally:
        if changed:
            await select_pier(previous[0])


def mount_controls(device):
    slew_rates = writable_vector(device, "TELESCOPE_SLEW_RATE")
    modes = writable_vector(device, "TELESCOPE_TRACK_MODE")
    guide = device.get("GUIDE_RATE")
    if guide is None or not guide.enable:
        guide = {}
    guide_rates, guide_rate = guiding_rates(guide)
    preferred = (.25, .5, .75, 1.0)
    if "AM5" in device.devicename and guide:
        guide_rates = [rate for rate in preferred if all(getfloat(guide.member(key).min) <= rate <= getfloat(guide.member(key).max) for key in guide)]
        guide_rate = next((rate for rate in guide_rates if all(abs(getfloat(guide[key])-rate)<.001 for key in guide)), None)
    else:
        guide_rates = [rate for rate in preferred if rate in guide_rates]
    if device.devicename == "LX200 OnStep" and guide:
        guide_rates = [rate for rate, key in ONSTEP_GUIDE_SWITCHES.items() if key in slew_rates]
    elif getattr(guide, "perm", "ro") == "ro":
        guide_rates = []
    return {
        "can_go_home": "GO" in writable_vector(device, "TELESCOPE_HOME"),
        "tracking_modes": [mode for mode, key in TRACKING_MODES.items() if key in modes],
        "tracking_mode": next((mode for mode, key in TRACKING_MODES.items() if modes.get(key) == "On"), None),
        "guide_rates": guide_rates,
        "guide_linked_slew_rates": list(ONSTEP_GUIDE_SWITCHES.values()) if device.devicename == "LX200 OnStep" else [],
        "guide_rate": guide_rate,
        "axis_guide_rates": {
            axis: next((getfloat(guide[key]) for key in guide if key.upper().split("_")[-1] in names),guide_rate)
            for axis,names in (("ra",{"RA","WE"}),("dec",{"DEC","DE","NS"}))
        },
        "slew_rates": [{"id": key, "label": slew_rates.member(key).label, "selected": slew_rates[key]=="On"}
                       for key in slew_rates],
        "directions": [direction for direction, (field, key) in MOTION_DIRECTIONS.items()
                       if key in writable_vector(device, field)],
    }


async def confirm_mount_setting(url, device, field, matches):
    deadline = asyncio.get_running_loop().time() + 4
    while asyncio.get_running_loop().time() < deadline:
        service(url)
        current = vector(device, field)
        if current.state == "Alert":
            raise ValueError("The mount rejected the setting")
        if matches(current):
            return
        await asyncio.sleep(.05)
    raise ValueError("The mount did not confirm the setting")


POWER_BANKS = {"dc": "POWER_CHANNELS", "usb": "USB_PORTS", "restore": "STATE_SAVE"}
WANDERER_PRO_V3 = "WandererBox Pro V3"
WANDERER_OUTLETS = {
    "dc": {"DC3-4": "DC 3–4", "DC8-9": "DC 8–9", "DC10-11": "DC 10–11"},
    "usb": {"USB3.0_1": "USB 3.0 port 1", "USB3.0_2": "USB 3.0 port 2", "USB3.0_3": "USB 3.0 port 3",
            "USB2.0_1-3": "USB 2.0 ports 1–3", "USB2.0_4-6": "USB 2.0 ports 4–6"},
}
POWER_FIELDS = frozenset(POWER_BANKS.values()) | {"POWER_Monitor", "POWER_SENSORS"} | {
    field for outlets in WANDERER_OUTLETS.values() for field in outlets
}


def power_state_known(backend, device, field, prop):
    if field in ("POWER_CHANNELS", "USB_PORTS") and terrans_named_outlets(device):
        return prop.state == "Ok"
    if prop.state == "Busy":
        return False
    key = (device.devicename, field)
    if backend.power_updates.get(key, 0) > backend.power_alerts.get(key, 0):
        return True
    # Terrans publishes unchanged defaults only in the definition. The
    # voltage update follows its DC and USB polling in the same timer cycle.
    sensors = device.get("POWER_SENSORS")
    if (field in ("POWER_CHANNELS", "USB_PORTS") and prop.state != "Alert"
            and sensors is not None and sensors.state == "Ok"):
        with suppress(Unsupported, ValueError):
            voltage = number(device, "POWER_SENSORS", "SENSOR_VOLTAGE")
            return math.isfinite(voltage) and voltage > 0 and (
                prop.state == "Ok" or all(value == "Off" for value in prop.values())
            )
    return False


def power_status(device, backend):
    channels = []
    wanderer = device.devicename == WANDERER_PRO_V3
    for bank in ("dc", "usb"):
        if wanderer:
            for field, label in WANDERER_OUTLETS[bank].items():
                prop = writable_vector(device, field)
                if {"INDI_ENABLED", "INDI_DISABLED"} <= prop.keys():
                    valid = {prop["INDI_ENABLED"], prop["INDI_DISABLED"]} == {"On", "Off"}
                    valid = valid and power_state_known(backend, device, field, prop)
                    channels.append({"bank": bank, "id": field, "label": label,
                                     "enabled": prop["INDI_ENABLED"] == "On" if valid else None})
        else:
            prop = writable_vector(device, POWER_BANKS[bank])
            if prop:
                valid = power_state_known(backend, device, POWER_BANKS[bank], prop)
                channels.extend({"bank": bank, "id": key, "label": prop.member(key).label or key,
                                 "enabled": prop[key] == "On" if valid else None} for key in prop)
    restore = writable_vector(device, POWER_BANKS["restore"])
    readings = {}
    field = "POWER_Monitor" if wanderer else "POWER_SENSORS"
    members = (("voltage", "VOLTAGE"), ("current", "TOTAL_CURRENT")) if wanderer else (
        ("voltage", "SENSOR_VOLTAGE"), ("current", "SENSOR_CURRENT"), ("watts", "SENSOR_POWER"))
    for key, member in members:
        with suppress(Unsupported, ValueError):
            prop = vector(device, field)
            if prop.state == "Ok":
                readings[key] = number(device, field, member)
    return {"channels": channels, "restore": restore["SAVE_STATE"] == "On" if
            "SAVE_STATE" in restore and "DISABLE_SAVE" in restore else None, **readings}


def terrans_named_outlets(device):
    with suppress(Unsupported):
        return (device.devicename == "TerransPowerBoxGoV2"
                and value(device, "DRIVER_INFO", "DRIVER_VERSION") in ("1.2", "1.3"))
    return False


async def set_power_states(backend, device, requested):
    if not device_connected(device):
        raise ValueError("Connect the power box first")
    vectors = {}
    for bank, channel, enabled in requested:
        separate = device.devicename == WANDERER_PRO_V3 and bank != "restore"
        field = channel if separate else POWER_BANKS[bank]
        prop = writable_vector(device, field)
        if separate:
            if channel not in WANDERER_OUTLETS[bank] or not {"INDI_ENABLED", "INDI_DISABLED"} <= prop.keys():
                raise Unsupported("The driver does not expose that outlet")
            members = {"INDI_ENABLED": enabled, "INDI_DISABLED": not enabled}
        elif bank == "restore":
            if not {"SAVE_STATE", "DISABLE_SAVE"} <= prop.keys():
                raise Unsupported("The driver does not expose power-off state retention")
            members = {"SAVE_STATE": enabled, "DISABLE_SAVE": not enabled}
        else:
            if channel not in prop:
                raise Unsupported("The driver does not expose that outlet")
            members = {channel: enabled}
        vectors.setdefault((field, bank, separate), {}).update(
            {member: "On" if selected else "Off" for member, selected in members.items()}
        )

    for (field, bank, separate), members in vectors.items():
        prop = writable_vector(device, field)
        if not members.keys() <= prop.keys():
            raise Unsupported("A power outlet became unavailable. Refresh the power box before retrying.")
        if not separate and bank != "restore" and not terrans_named_outlets(device):
            # Fetch current values immediately before writing the ordered vector.
            if members.keys() != prop.keys() and not power_state_known(backend, device, field, prop):
                raise ValueError(f"The power box has not confirmed {bank.upper()} outlet states.")
            changes = {member: members.get(member, prop[member]) for member in prop}
        else:
            changes = members
        if (all(prop[k] == v for k, v in changes.items()) and
                power_state_known(backend, device, field, prop)):
            continue
        if terrans_named_outlets(device) and bank != "restore":
            # Stagger outlet power-up to let downstream USB devices enumerate.
            for member, desired in changes.items():
                if not device_connected(device):
                    raise ValueError("The power box lost its USB connection during Save. Check which outlets applied before retrying.")
                prop = vector(device, field)
                if prop[member] != desired or not power_state_known(backend, device, field, prop):
                    await write_power_vector(backend, device, field, bank, separate, {member: desired})
                    if bank == "usb" and desired == "On":
                        await asyncio.sleep(1)
        else:
            await write_power_vector(backend, device, field, bank, separate, changes)

    if terrans_named_outlets(device):
        if not device_connected(device):
            raise ValueError("The power box lost its USB connection during Save. Check which outlets applied before retrying.")
        for (field, _, _), members in vectors.items():
            prop = writable_vector(device, field)
            if not all(prop.get(member) == value for member, value in members.items()) or not power_state_known(
                backend, device, field, prop
            ):
                raise ValueError(f"The power box did not retain all requested {field} settings. Check the outlet readings before retrying.")


async def write_power_vector(backend, device, field, bank, separate_outlet, changes):
    key = (device.devicename, field)
    revision = backend.power_updates.get(key, 0)
    monitor_key = (device.devicename, "POWER_Monitor")
    monitor_revision = backend.power_updates.get(monitor_key, 0)
    backend.power_alerts.pop(key, None)
    if bank == "restore" or separate_outlet:
        await send(backend, device, field, changes, wait=False)
    else:
        # Older INDI PowerInterface builds process bank members by position.
        # Send the complete vector in driver order. IPyClient sorts Off before On.
        message = ET.Element("newSwitchVector", device=device.devicename, name=field)
        for member, value in changes.items():
            ET.SubElement(message, "oneSwitch", name=member).text = value
        diagnostic_trace.record("indi", "command", device=device.devicename, property=field)
        await backend.send(message)
    deadline = asyncio.get_running_loop().time() + 10
    while asyncio.get_running_loop().time() < deadline:
        service(URL)
        if not device_connected(device):
            raise ValueError("The power box lost its USB connection during Save. Check which outlets applied before retrying.")
        current = vector(device, field)
        updated = backend.power_updates.get(key, 0)
        if updated > revision:
            alert_revision = backend.power_alerts.get(key)
            matches = all(current[k] == v for k, v in changes.items())
            if separate_outlet:
                # Most Wanderer vectors echo the requested state before serial telemetry reports it.
                # USB 3.0 port 1 publishes only the device telemetry.
                first_readback = revision + (1 if field == "USB3.0_1" else 2)
                if (updated >= first_readback and backend.power_updates.get(monitor_key, 0) > monitor_revision
                        and matches and current.state in ("Ok", "Idle")):
                    return
            elif matches and current.state == "Ok":
                return
            elif (matches and not terrans_named_outlets(device) and alert_revision is not None
                  and updated > alert_revision and current.state != "Busy"):
                return
        await asyncio.sleep(.1)
    raise ValueError("The power box did not confirm the requested outlet states. Check the current readings before retrying.")



def serial_port(device):
    with suppress(Unsupported):
        if enabled(device, "CONNECTION_MODE", "CONNECTION_TCP"):
            return None
    with suppress(Unsupported):
        port = value(device, "DEVICE_PORT", "PORT")
        if isinstance(port, str) and port.startswith("/dev/") and os.path.exists(port):
            return os.path.realpath(port)
    return None


def mount_home_position(device):
    """Mechanical reference in hour angle and declination, independent of RA drift."""
    from astropy.time import Time
    import astropy.units as u
    ra = number(device, "EQUATORIAL_EOD_COORD", "RA")
    dec = number(device, "EQUATORIAL_EOD_COORD", "DEC")
    longitude = number(device, "GEOGRAPHIC_COORD", "LONG")
    hour_angle = (Time.now().sidereal_time("apparent", longitude=longitude*u.deg).hour-ra+12)%24-12
    return hour_angle, dec


def home_position_matches(start, current):
    ha = ((current[0]-start[0]+12)%24-12)*15
    return abs(current[1]-start[1]) <= .15 and abs(ha) <= .15


def onstep_at_home(device):
    try:
        return "at home" in value(device, "OnStep Status", "Park").casefold()
    except (Unsupported, KeyError):
        return False


async def change_connection(backend,device,kind,status):
    if status and kind == "camera" and dslr.is_dslr(device.devicename):
        if not await asyncio.to_thread(dslr.supported, device.devicename):
            raise ValueError("This camera is not listed for remote capture by the installed Linux camera SDK")
    if device_connected(device) == status and vector(device, "CONNECTION").state in ("Ok", "Idle"):
        return
    if status:
        port = serial_port(device)
        if kind == "switch" and port not in serial_inventory():
            raise ValueError("Select and save the power box serial port before connecting")
        if port:
            for peer in backend.values():
                if peer is not device and device_connected(peer) and serial_port(peer) == port:
                    raise ValueError(f"The selected serial port is in use by {display_name(peer.devicename)}")
    if kind == "camera":
        backend.sensor_temperatures.pop(device.devicename, None)
    await send(backend,device,"CONNECTION",{"CONNECT":"On" if status else "Off","DISCONNECT":"Off" if status else "On"},wait=False)
    # Wheels such as the Phoenix wait for their initial rotation before
    # acknowledging the connection. The Phoenix driver allows up to 20 s.
    timeout = {"filterwheel":25,"focuser":20,"camera":12,"switch":24,"telescope":35}.get(kind, 5) if status else 5
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        service(URL)
        current = vector(device,"CONNECTION")
        if current.state == "Alert":
            raise ValueError("The INDI driver rejected the connection change")
        connect = enabled(device,"CONNECTION","CONNECT")
        disconnect = enabled(device,"CONNECTION","DISCONNECT")
        if connect == status and disconnect != status and current.state in ("Ok","Idle"):
            if status:
                remember_serial(backend, device)
            else:
                backend.serial_sessions.pop(device.devicename, None)
            if kind == "camera" and status and not dslr.is_dslr(device.devicename):
                await backend.send_getProperties(device.devicename, "CCD_TEMPERATURE")
            return
        await asyncio.sleep(.05)
    raise ValueError("The INDI driver did not confirm the requested connection state")

async def assign_serial(backend, device, path, baud_rate=None):
    if enabled(device,"CONNECTION","CONNECT"):
        raise ValueError("Disconnect the device before changing its serial port")
    if "CONNECTION_MODE" in device and device["CONNECTION_MODE"].enable:
        await send(backend,device,"CONNECTION_MODE",{"CONNECTION_SERIAL":"On"})
    await send(backend,device,"DEVICE_PORT",{"PORT":path})
    if baud_rate is not None:
        baud=str(baud_rate)
        choices=vector(device,"DEVICE_BAUD_RATE")
        name=next((name for name in choices if name in (baud,"BAUD_"+baud)),None)
        if name is None:raise Unsupported("Driver does not report the requested baud rate")
        await send(backend,device,"DEVICE_BAUD_RATE",{name:"On"})
    if "CONFIG_PROCESS" in device and device["CONFIG_PROCESS"].enable:
        await send(backend,device,"CONFIG_PROCESS",{"CONFIG_SAVE":"On"},wait=False)


async def set_mount_location(backend, device, coordinates, latitude, longitude, elevation):
    if getfloat(coordinates.member("LONG").min) >= 0:
        longitude %= 360
    site = {"LAT":latitude,"LONG":longitude}
    if "ELEV" in coordinates and elevation is not None:
        site["ELEV"] = elevation
    await send(backend,device,"GEOGRAPHIC_COORD",site,wait=False)
    deadline = asyncio.get_running_loop().time()+5
    while True:
        if coordinates.state == "Alert":
            raise ValueError("The mount rejected the observing location")
        delta_long = (getfloat(coordinates["LONG"]) - longitude + 180) % 360 - 180
        if (coordinates.state != "Busy" and abs(delta_long) < .002
                and abs(getfloat(coordinates["LAT"]) - latitude) < .002
                and ("ELEV" not in site or abs(getfloat(coordinates["ELEV"]) - elevation) < 2)):
            return
        if asyncio.get_running_loop().time() >= deadline:
            raise ValueError("The mount did not confirm the updated observing location")
        await asyncio.sleep(.1)


async def sync_connected_mount(backend, device, location=None):
    with connection() as db:
        settings = dict(db.execute("SELECT key,value FROM app_metadata WHERE key IN (?,?,?)",
                                   ("observatory_location", "mount_clock_zone", "mount_synced_location")))
    if location is None:
        location = json.loads(settings.get("observatory_location", settings.get("mount_synced_location", "null")))
    zone_settings = json.loads(settings.get("mount_clock_zone", "null"))
    with connection() as db:
        record = db.execute("SELECT configuration FROM rig_profiles WHERE id=(SELECT value FROM app_metadata WHERE key='active_rig_profile')").fetchone()
    preferences = json.loads(record[0]).get("preferences",{}) if record else {}
    if preferences.get("astroapp.mount.zone"):
        zone_settings = {"timezone":preferences["astroapp.mount.zone"],"apply_dst":preferences.get("astroapp.mount.dst","true")!="false"}

    warnings = []
    required = {"TIME_UTC", "GEOGRAPHIC_COORD"} if location else {"TIME_UTC"}

    def available():
        return all(writable_vector(device, field) for field in required)

    deadline = asyncio.get_running_loop().time() + 8
    while not available() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(.1)

    now = datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo(zone_settings["timezone"])) if zone_settings else now.astimezone()
    manual = preferences.get("astroapp.mount.manual")
    if manual and zone_settings:
        with suppress(ValueError):
            local = datetime.fromisoformat(manual).replace(tzinfo=ZoneInfo(zone_settings["timezone"]))
            now = local.astimezone(timezone.utc)
    offset = local.utcoffset()
    if zone_settings and not zone_settings["apply_dst"] and local.dst():
        offset -= local.dst()
        if manual:
            now = local.replace(tzinfo=timezone(offset)).astimezone(timezone.utc)
    clock = writable_vector(device, "TIME_UTC")
    if {"UTC", "OFFSET"} <= clock.keys():
        try:
            await set_mount_clock(backend, device, now.strftime("%Y-%m-%dT%H:%M:%S"), offset.total_seconds() / 3600)
        except ValueError as exc:
            warnings.append(str(exc))
    else:
        warnings.append("The mount driver did not expose a writable clock")

    coordinates = writable_vector(device, "GEOGRAPHIC_COORD")
    if location and {"LAT", "LONG"} <= coordinates.keys():
        try:
            await set_mount_location(backend, device, coordinates, location["latitude"],
                                     location["longitude"], location.get("elevation"))
        except ValueError as exc:
            warnings.append(str(exc))
    elif location:
        warnings.append("The mount driver did not expose a writable observing location")
    else:
        warnings.append("Save an observing location in Profile management to sync it to the mount")
    for warning in warnings:
        logging.getLogger(__name__).warning("%s: %s", device.devicename, warning)
    return warnings


async def put(url,path,**params):
    backend,device,kind,member=selected(url,path)
    if kind == "switch" and member == "powerstate":
        await set_power_states(backend, device, params["Changes"])
        return
    if member=="connected":
        async with backend.connection_lock:
            was_connected = device_connected(device)
            await change_connection(backend,device,kind,params["Connected"])
            if kind == "telescope" and params["Connected"]:
                warnings = await sync_connected_mount(backend, device, params.get("Location"))
                if not was_connected or device.devicename not in backend.home_positions:
                    with suppress(ValueError, Unsupported, KeyError):
                        backend.home_positions[device.devicename] = mount_home_position(device)
                return warnings
            if kind == "telescope" and not params["Connected"]:
                backend.home_positions.pop(device.devicename, None)
        return
    if kind=="camera":
        if member == "auto_white_balance":
            from .images import set_preview_white_balance
            set_preview_white_balance(int(path.split("/")[-2]),params["Enabled"])
            return
        if member == "antidew":
            await set_antidew(backend,device,params["Enabled"],int(path.split("/")[-2]))
            return

        if member in ("startexposure","prepareexposure"):
            frame_types={"Light":"LIGHT","Dark":"DARK","Flat":"FLAT","Bias":"BIAS","Dark flat":"DARK"}
            frame_type=frame_types[params.get("FrameType","Light" if params["Light"] else "Dark")]
            await send(backend,device,"CCD_FRAME_TYPE",{"FRAME_"+frame_type:"On"})
            if "UPLOAD_MODE" in device and device["UPLOAD_MODE"].enable:
                await send(backend,device,"UPLOAD_MODE",{"UPLOAD_CLIENT":"On"})
            if compression := writable_vector(device, "CCD_COMPRESSION"):
                mode = next((key for key in ("INDI_DISABLED", "CCD_RAW") if key in compression), None)
                if mode:
                    await send(backend, device, "CCD_COMPRESSION", {mode:"On"})
            if dslr.is_dslr(device.devicename):
                encoding = writable_vector(device, "CCD_TRANSFER_FORMAT")
                if "FORMAT_FITS" in encoding and encoding["FORMAT_FITS"] != "On":
                    await send(backend, device, "CCD_TRANSFER_FORMAT", {"FORMAT_FITS":"On"})
            vector(device,"CCD1")
            await backend.send_enableBLOB("Also",device.devicename,"CCD1")
            backend.images.pop(device.devicename,None)
            if member == "prepareexposure":
                backend.pending.discard(device.devicename)
                return
        if member in ("startexposure","triggerexposure"):
            backend.pending.add(device.devicename)
            await send(backend,device,"CCD_EXPOSURE",{"CCD_EXPOSURE_VALUE":params["Duration"]},wait=False)
            return
        if member=="abortexposure":
            backend.pending.discard(device.devicename)
            backend.images.pop(device.devicename,None)
            await send(backend,device,"CCD_ABORT_EXPOSURE",{"ABORT":"On"},wait=False)
            await backend.send_enableBLOB("Never",device.devicename,"CCD1")
            return
        if member == "gain" and dslr.is_dslr(device.devicename):
            prop, choices = iso_choices(device)
            key = choices.get(params["Gain"])
            if key is None:
                raise ValueError("Select one of the ISO values reported by the camera")
            if prop[key] != "On":
                await send(backend, device, "CCD_ISO", {key:"On"})
            return
        if member in ("gain","offset"):
            field,key=await wait_camera_control(backend,device,member)
            await send(backend,device,field,{key:params[member.capitalize()]})
            return
        if member in ("cooleron","setccdtemperature"):
            supported = can_switch_cooler(device) if member == "cooleron" else can_set_temperature(device)
            if not supported:
                raise Unsupported("The camera does not support the requested cooling control")
            field = "CCD_COOLER" if member == "cooleron" else "CCD_TEMPERATURE"
            before = backend.cooler_updates.get((device.devicename,field),0)
            if member == "cooleron":
                changes = {"COOLER_ON" if params["CoolerOn"] else "COOLER_OFF":"On"}
            else:
                changes = {next(iter(vector(device,field))):params["SetCCDTemperature"]}
            await send(backend,device,field,changes,wait=False)
            for _ in range(50):
                service(URL)
                if backend.cooler_updates.get((device.devicename,field),0) != before:
                    current = vector(device,field)
                    if current.state == "Alert":
                        raise ValueError("Camera rejected the cooler command. Check the cooler's external power and driver logs.")
                    return
                await asyncio.sleep(.1)
            raise ValueError(f"No cooler confirmation from {field}")
        if member in ("binx","biny","startx","starty","numx","numy"):
            field,key=CAMERA_VALUES[member]
            value_to_set=next(iter(params.values()))
            if member.startswith("num"):
                value_to_set*=number(device,"CCD_BINNING","HOR_BIN" if member=="numx" else "VER_BIN")
            await send(backend,device,field,{key:value_to_set})
            return
    if kind=="telescope":
        if member=="syncsite":
            coordinates = writable_vector(device,"GEOGRAPHIC_COORD")
            clock = writable_vector(device,"TIME_UTC")
            if not {"LAT","LONG"}<=coordinates.keys() or not {"UTC","OFFSET"}<=clock.keys():
                raise Unsupported("The mount driver does not expose writable site and clock controls")
            await set_mount_location(backend, device, coordinates, params["latitude"], params["longitude"], params["elevation"])
            await set_mount_clock(backend,device,params["utc"],params["offset"])
            return
        if member=="tracking":
            field = "TELESCOPE_TRACK_STATE"
            choice = "TRACK_ON" if params["Tracking"] else "TRACK_OFF"
            # INDI reports Busy while continuous tracking is on.
            await send(backend, device, field, {choice: "On"}, wait=False)
            await confirm_mount_setting(url, device, field, lambda current: current.get(choice) == "On")
            return
        if member in ("park","unpark"):
            await send(backend,device,"TELESCOPE_PARK",{member.upper():"On"},wait=False)
            return
        if member=="slewtocoordinatesasync":
            if "AM5" in device.devicename or device.devicename == "LX200 OnStep":
                await synchronize_mount_clock(backend,device)
            mode = vector(device,"ON_COORD_SET")
            if mode.get("TRACK")!="On":
                await send(backend,device,"ON_COORD_SET",{key:"On" if key=="TRACK" else "Off" for key in mode},wait=False)
                deadline = asyncio.get_running_loop().time()+3
                while mode.get("TRACK")!="On":
                    if mode.state=="Alert" or asyncio.get_running_loop().time()>=deadline:
                        raise ValueError("The mount did not confirm GoTo and track mode")
                    await asyncio.sleep(.05)
            field = "EQUATORIAL_EOD_COORD"
            message_before = next(iter(device.messages),None)
            count_before,_ = backend.slew_updates.get(device.devicename,(0,None))
            await send(backend,device,field,{"RA":params["RightAscension"],"DEC":params["Declination"]},wait=False)
            deadline = asyncio.get_running_loop().time()+8
            while True:
                coordinates = vector(device,field)
                count,state = backend.slew_updates.get(device.devicename,(0,None))
                if count>count_before and state=="Busy":
                    break
                separation_ra = abs((getfloat(coordinates["RA"])-params["RightAscension"]+12)%24-12)*15
                separation_dec = abs(getfloat(coordinates["DEC"])-params["Declination"])
                if count>count_before and state!="Alert" and max(separation_ra,separation_dec)<.01:
                    break
                if (count>count_before and state=="Alert") or asyncio.get_running_loop().time()>=deadline:
                    message = next(iter(device.messages),None)
                    detail = message[1] if message and message!=message_before else "Mount did not acknowledge the GoTo command"
                    raise ValueError(detail)
                await asyncio.sleep(.1)
            return
        if member=="synctocoordinates":
            # INDI sync: select SYNC in ON_COORD_SET, send the coordinates the
            # telescope is actually pointing at, then restore GoTo-and-track.
            mode = vector(device,"ON_COORD_SET")
            if "SYNC" not in writable_vector(device,"ON_COORD_SET"):
                raise Unsupported("The mount driver does not offer INDI sync")
            previous = next((key for key in mode if mode.get(key)=="On"),"TRACK")

            async def select(choice):
                await send(backend,device,"ON_COORD_SET",{key:"On" if key==choice else "Off" for key in mode},wait=False)
                deadline = asyncio.get_running_loop().time()+3
                while mode.get(choice)!="On":
                    if mode.state=="Alert" or asyncio.get_running_loop().time()>=deadline:
                        raise ValueError("The mount did not confirm the coordinate mode for sync")
                    await asyncio.sleep(.05)
            field = "EQUATORIAL_EOD_COORD"
            coordinates = vector(device,field)
            try:
                await select("SYNC")
                await send(backend,device,field,{"RA":params["RightAscension"],"DEC":params["Declination"]},wait=False)
                deadline = asyncio.get_running_loop().time()+6
                while True:
                    if coordinates.state=="Alert":
                        raise ValueError("The mount rejected the sync")
                    separation_ra = abs((getfloat(coordinates["RA"])-params["RightAscension"]+12)%24-12)*15
                    separation_dec = abs(getfloat(coordinates["DEC"])-params["Declination"])
                    if coordinates.state!="Busy" and max(separation_ra,separation_dec)<.02:
                        break
                    if asyncio.get_running_loop().time()>=deadline:
                        raise ValueError("The mount did not confirm the synced coordinates")
                    await asyncio.sleep(.1)
            finally:
                if previous!="SYNC":
                    with suppress(ValueError, Unsupported):
                        await select(previous if previous in mode else "TRACK")
            return
        if member=="abortslew":
            await send(backend,device,"TELESCOPE_ABORT_MOTION",{"ABORT":"On"},wait=False)
            return
    if kind == "telescope" and member == "manualrate":
        choice = params["Rate"]
        rates = vector(device, "TELESCOPE_SLEW_RATE")
        if choice not in rates:
            raise Unsupported("The mount does not offer that slew rate")
        if rates[choice] != "On":
            await send(backend, device, "TELESCOPE_SLEW_RATE",
                       {key: "On" if key == choice else "Off" for key in rates}, wait=False)
            deadline = asyncio.get_running_loop().time() + 3
            while not enabled(device, "TELESCOPE_SLEW_RATE", choice):
                if rates.state == "Alert" or asyncio.get_running_loop().time() >= deadline:
                    raise ValueError("The mount did not confirm the selected slew rate")
                await asyncio.sleep(.05)
        return
    if kind == "telescope" and member == "manualmotion":
        field, choice = MOTION_DIRECTIONS[params["Direction"]]
        movement = vector(device, field)
        key = (device.devicename, field)
        revision = backend.motion_updates.get(key, 0)
        switches = {name: "On" if params["Start"] and name == choice else "Off" for name in movement}
        await send(backend, device, field, switches, wait=False)
        deadline = asyncio.get_running_loop().time() + 3
        while asyncio.get_running_loop().time() < deadline:
            service(url)
            if backend.motion_updates.get(key, 0) != revision:
                if movement.state == "Alert":
                    break
                if all(movement.get(name) == setting for name, setting in switches.items()):
                    return
            await asyncio.sleep(.05)
        action = "start" if params["Start"] else "stop"
        raise ValueError(f"The mount did not confirm manual slew {action}")
        return
    if kind == "telescope" and member == "gohome":
        field = "TELESCOPE_HOME"
        if "GO" not in writable_vector(device, field):
            raise Unsupported("The mount does not support GoTo Home")
        revision = backend.home_updates.get(device.devicename, 0)
        status_revision = backend.onstep_status_updates.get(device.devicename,0)
        settled_since = None
        await send(backend, device, field, {"GO": "On"}, wait=False)
        deadline = asyncio.get_running_loop().time() + 120
        while asyncio.get_running_loop().time() < deadline:
            ensure_running = service(url) is backend and device_connected(device)
            if not ensure_running:
                raise ValueError("The mount disconnected while going home")
            current = vector(device, field)
            if params["Stop"].is_set():
                raise ValueError("GoTo Home aborted")
            moving = vector(device,"EQUATORIAL_EOD_COORD").state == "Busy"
            fresh = backend.home_updates.get(device.devicename, 0) > revision
            if not moving and backend.onstep_status_updates.get(device.devicename,0)>status_revision and onstep_at_home(device):
                logging.getLogger(__name__).info("%s confirmed home through OnStep Status", device.devicename)
                return
            if fresh and not moving and device.devicename in backend.home_positions:
                with suppress(ValueError, Unsupported, KeyError):
                    if home_position_matches(backend.home_positions[device.devicename],mount_home_position(device)):
                        settled_since = settled_since or time.monotonic()
                        if time.monotonic()-settled_since >= 2 and current.state != "Alert":
                            logging.getLogger(__name__).info("%s returned to connection position", device.devicename)
                            return
                    else:
                        settled_since = None
            else:
                settled_since = None
            if fresh:
                if current.state == "Alert":
                    raise ValueError("The mount rejected GoTo Home")
                if current.state in ("Idle", "Ok") and current.get("GO") != "On":
                    return
            await asyncio.sleep(.1)
        raise ValueError("The mount did not confirm arrival at home")
    if kind == "telescope" and member == "cometrate":
        if not await get(url, path.replace("cometrate","customtracking")):
            raise Unsupported("The mount does not offer custom equatorial tracking rates")
        field = "TELESCOPE_TRACK_RATE"
        rates = {"TRACK_RATE_RA": params["RA"], "TRACK_RATE_DE": params["Dec"]}
        await send(backend, device, field, rates, wait=False)
        await confirm_mount_setting(url, device, field,
                                    lambda prop: all(abs(getfloat(prop[key])-rate)<.0001 for key,rate in rates.items()))
        if writable_vector(device,"TELESCOPE_TRACK_MODE")["TRACK_CUSTOM"] != "On":
            field = "TELESCOPE_TRACK_MODE"
            await send(backend,device,field,{"TRACK_CUSTOM":"On"},wait=False)
            await confirm_mount_setting(url,device,field,lambda prop:prop.get("TRACK_CUSTOM")=="On")
        return
    if kind == "telescope" and member == "trackingmode":
        field = "TELESCOPE_TRACK_MODE"
        modes = writable_vector(device, field)
        choice = TRACKING_MODES.get(params["Mode"])
        if choice not in modes:
            raise Unsupported("The mount does not offer that tracking mode")
        if modes[choice] != "On":
            await send(backend, device, field, {key: "On" if key == choice else "Off" for key in modes}, wait=False)
            await confirm_mount_setting(url, device, field, lambda current: current.get(choice) == "On")
        return
    if kind == "telescope" and member == "guiderate":
        field = "GUIDE_RATE"
        guide = writable_vector(device, field)
        controls = mount_controls(device)
        choices, current = controls["guide_rates"], controls["guide_rate"]
        rate = params["Rate"]
        if rate not in choices:
            raise Unsupported("The mount does not offer that guiding rate")
        if rate != current:
            previous_slew = None
            if device.devicename == "LX200 OnStep":
                slew = "TELESCOPE_SLEW_RATE"
                choice = ONSTEP_GUIDE_SWITCHES[rate]
                switches = writable_vector(device, slew)
                previous_slew = next((key for key in switches
                                      if switches[key] == "On" and key not in ONSTEP_GUIDE_SWITCHES.values()), None)
                # R0/R1/R2 update both manual speed and pulse guide speed.
                await send(backend, device, slew, {key: "On" if key == choice else "Off" for key in switches}, wait=False)
                await confirm_mount_setting(url, device, slew, lambda vector: vector.get(choice) == "On")
            else:
                await send(backend, device, field, {key: rate for key in guide}, wait=False)
            try:
                await confirm_mount_setting(url, device, field, lambda vector:
                                            bool(vector) and all(abs(getfloat(vector[key])-rate)<.001 for key in vector))
            finally:
                if previous_slew:
                    await put(url, path.removesuffix("guiderate") + "manualrate", Rate=previous_slew)
        return
    if kind == "filterwheel" and member == "names":
        names = vector(device, "FILTER_NAME")
        proposed = params["Names"]
        if len(proposed) != len(names):
            raise ValueError(f"This filter wheel reports {len(names)} slots")
        updates = dict(zip(names.keys(), proposed))
        if all(names[key] == value for key, value in updates.items()):
            return
        await send(backend, device, "FILTER_NAME", updates, wait=False)
        # Wait for the returned text, so the previous Ok state alone cannot
        # acknowledge an edit. INDI FilterInterface persists accepted names.
        deadline = asyncio.get_running_loop().time() + 5
        while asyncio.get_running_loop().time() < deadline:
            service(url)
            names = vector(device, "FILTER_NAME")
            if names.state == "Alert":
                raise ValueError("The INDI driver rejected the filter names")
            if names.state == "Ok" and all(names[key] == value for key, value in updates.items()):
                return
            await asyncio.sleep(.05)
        raise ValueError("The INDI driver did not confirm the filter names")
    if kind == "focuser" and member == "maxstep":
        limit = params["Limit"]
        if not device_connected(device) or vector(device,PRIMARY[kind]).state=="Busy":
            raise ValueError("Connect an idle focuser before changing its travel limit")
        if limit < number(device,PRIMARY[kind]):
            raise ValueError("Travel limit cannot be below the current focuser position")
        hardware = writable_vector(device,"FOCUS_MAX")
        if "FOCUS_MAX_VALUE" in hardware:
            item=hardware.member("FOCUS_MAX_VALUE")
            if not getfloat(item.min)<=limit<=getfloat(item.max):
                raise ValueError("Limit exceeds the driver's supported range")
            await send(backend,device,"FOCUS_MAX",{"FOCUS_MAX_VALUE":limit})
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                prop=vector(device,"FOCUS_MAX")
                if prop.state=="Alert":
                    raise ValueError("The focuser rejected the travel limit")
                if prop.state in ("Ok","Idle") and getfloat(prop["FOCUS_MAX_VALUE"])==limit:
                    return
                await asyncio.sleep(.1)
            raise ValueError("The focuser did not confirm the travel limit")
        maximum=getfloat(vector(device,PRIMARY[kind]).member(next(iter(vector(device,PRIMARY[kind])))).max)
        if limit>maximum:
            raise ValueError("Limit exceeds the driver's supported travel")
        with connection() as db:
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",("focus_limit:"+device.devicename,str(limit)))
        return
    if kind == "focuser" and member == "halt":
        await send(backend, device, "FOCUS_ABORT_MOTION", {"ABORT": "On"}, wait=False)
        return
    if (kind,member) in (("focuser","move"),("filterwheel","position"),("rotator","move")):
        field=PRIMARY[kind]
        if kind=="focuser" and not 0<=params["Position"]<=await get(url,path.replace("move","maxstep")):
            raise ValueError("Focus position exceeds the configured travel limit")
        await send(backend,device,field,{next(iter(vector(device,field))):params["Position"]+(kind=="filterwheel")},wait=False)
        return
    if member=="serialport" and kind in ("telescope","focuser","switch"):
        path=params["Port"]
        if not any(path in links for links in serial_inventory().values()):
            raise ValueError("Choose an attached local USB serial port")
        await assign_serial(backend, device, path, params.get("Baud"))
        return
    raise Unsupported(f"Local {kind} driver does not support {member}")


def decode_fits(blob,width,height):
    import numpy as np
    with fits.open(io.BytesIO(blob),memmap=False) as hdus:
        pixels=hdus[0].data
        if pixels is None:raise ValueError("INDI FITS frame has no pixel data")
        if pixels.ndim==3 and pixels.shape[0]==3:
            pixels=pixels.transpose(1,2,0)
        if ((width and height and pixels.shape[:2] != (height, width)) or pixels.ndim not in (2,3)
                or pixels.dtype.kind not in "iuf" or pixels.shape[0] * pixels.shape[1] > 80_000_000):
            raise ValueError("INDI FITS dimensions or pixel type differ from camera settings")
        return np.array(pixels,copy=True)


async def camera_image(url,path,width,height,max_adu):
    backend,device,_,_=selected(url,path)
    blob=backend.images.pop(device.devicename,None)
    if blob is None:raise ValueError("Camera has not produced a FITS image")
    await backend.send_enableBLOB("Never",device.devicename,"CCD1")
    diagnostic_trace.record("indi", "image-received", device=device.devicename, bytes=len(blob),
                            width=width, height=height)
    return await asyncio.to_thread(decode_fits,blob,width,height)
