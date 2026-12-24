"""Saved observing sites and local INDI equipment assignments."""
import json
import sqlite3
import time
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from . import acquisition, local_indi, security, dslr
from .astronomy import SiteLocation
from .database import connection

router = APIRouter(prefix="/api/profiles", dependencies=[Depends(security.require_session)])
ROLES = {"main":"camera","second":"camera","third":"camera","guide":"camera","mount":"telescope",
         "eaf":"focuser","caa":"rotator","caaSecond":"rotator","caaThird":"rotator","efw":"filterwheel","power":"switch"}


class Rig(BaseModel):
    side: bool = False
    camera_count: Literal[2,3] = 3
    slots: dict[Literal["main","second","third","guide","mount","eaf","caa","caaSecond","caaThird","efw","power"], int]
    labels: dict[Literal["main","second","third"],str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_slots(self):
        if any(len(label)>10 for label in self.labels.values()):
            raise ValueError("Camera labels must be at most 10 characters")
        if any(number < 1 for number in self.slots.values()) or len(set(self.slots.values())) != len(self.slots):
            raise ValueError("Assign a different device to each slot")
        if not self.side and self.slots.keys() & {"second","third","caaSecond","caaThird"}:
            raise ValueError("Enable Side by Side for multiple imaging cameras")
        if self.camera_count == 2 and self.slots.keys() & {"third","caaThird"}:
            raise ValueError("Select three cameras to assign the third camera or rotator")
        return self


class Centering(BaseModel):
    probe: float = Field(default=3, gt=0, le=120)
    tolerance: float = Field(default=30, gt=0, le=1800)
    solve_slot: int | None = Field(default=None, ge=0, le=63)
    filters: dict[int, acquisition.motion.SolveFilter] = Field(default_factory=dict)


class DeviceProfile(Rig):
    optical_multiplier: float = Field(default=1, gt=0, le=20)
    optical_accessory_id: int | None = Field(default=None, ge=1)
    telescope_id: int | None = Field(default=None, ge=1)
    guide_scope_id: int | None = Field(default=None, ge=1)
    guiding_disabled: bool = False
    guiding_profile_id: int | None = Field(default=None, ge=1)
    centering: Centering = Field(default_factory=Centering)
    guide_rate: Literal[.25,.5,.75,1.] = .5


class Profile(DeviceProfile):
    name: str = Field(min_length=1,max_length=80)
    location: SiteLocation
    minimum_altitude: float = Field(ge=0,le=90)
    planner: dict = Field(default_factory=dict)


@router.get("")
def profiles():
    with connection() as db:
        records = db.execute("SELECT * FROM rig_profiles ORDER BY name").fetchall()
        names = dict(db.execute("SELECT id,name FROM indi_devices"))
    saved = []
    for row in records:
        profile = json.loads(row["configuration"])
        profile.pop("connected_devices", None)
        settings = profile.get("device_settings", {})
        profile["device_settings"] = {}
        for number in profile.get("slots", {}).values():
            info = dict(settings.get(str(number), {}))
            if number in names:
                info.setdefault("device_name", local_indi.display_name(names[number]))
            profile["device_settings"][str(number)] = info
        saved.append({"id":row["id"],"name":row["name"],**profile})
    return saved


SETTING_READS = {
    "camera": ("gain", "offset", "binx", "biny", "cooleron", "auto_white_balance", "antidew"),
    "filterwheel": ("names", "position", "filtersettings"),
    "switch": ("powerstatus",),
    "focuser": ("position",),
    "rotator": ("position",),
    "telescope": ("motioncontrols",),
}


async def capture_profile(profile, existing=None):
    with connection() as db:
        if profile.telescope_id is not None:
            telescope = db.execute("SELECT category FROM equipment WHERE id=?", (profile.telescope_id,)).fetchone()
            if telescope is None or telescope[0] not in {"Telescope", "Camera lens"}:
                raise HTTPException(422, "Choose a telescope or lens from Equipment Database")
        if profile.optical_accessory_id is not None:
            accessory = db.execute("SELECT category,properties FROM equipment WHERE id=?", (profile.optical_accessory_id,)).fetchone()
            if (not accessory or accessory["category"] not in {"Barlow","Reducer","Extender","HyperStar","Accessory"}
                    or json.loads(accessory["properties"]).get("multiplier") != profile.optical_multiplier):
                raise HTTPException(422, "Choose a matching reducer or Barlow from Equipment Database")
        if profile.guide_scope_id is not None:
            scope = db.execute("SELECT category FROM equipment WHERE id=?", (profile.guide_scope_id,)).fetchone()
            if not scope or scope[0] not in {"Guide scope", "OAG"}:
                raise HTTPException(422, "Choose a guide scope or OAG from Equipment Database")
    data = profile.model_dump(mode="json", exclude={"name"})
    if profile.guide_scope_id and profile.guiding_profile_id is None:
        with connection() as db:
            matches = db.execute("SELECT id FROM guide_profiles WHERE camera=? AND mount=? LIMIT 2",
                                 (profile.slots.get("guide"),profile.slots.get("mount"))).fetchall()
        if len(matches) == 1:
            data["guiding_profile_id"] = matches[0][0]
    if profile.guiding_profile_id is not None:
        with connection() as db:
            linked = db.execute("SELECT camera,mount FROM guide_profiles WHERE id=?", (profile.guiding_profile_id,)).fetchone()
        if linked is None or (linked["camera"],linked["mount"]) != (profile.slots.get("guide"),profile.slots.get("mount")):
            data["guiding_profile_id"] = None
    try:
        devices = await local_indi.present_devices(local_indi.URL)
    except ValueError:
        # Profiles also support equipment and site setup with the INDI service offline.
        if existing:
            data["device_settings"] = {str(number): existing["device_settings"][str(number)]
                                       for number in profile.slots.values()
                                       if str(number) in existing.get("device_settings", {})}
        return data
    assigned = set(profile.slots.values())
    connected = [item for item in devices if item.get("Connected") and item["DeviceNumber"] in assigned]
    snapshots = data["device_settings"] = {str(number): existing["device_settings"][str(number)]
                                          for number in assigned if existing
                                          and str(number) in existing.get("device_settings", {})}
    with connection() as db:
        names = dict(db.execute("SELECT id,name FROM indi_devices"))
    for number in assigned:
        if number in names:
            snapshots.setdefault(str(number), {"device_name": local_indi.display_name(names[number])})
    for item in connected:
        kind, number = item["DeviceType"], item["DeviceNumber"]
        settings = snapshots[str(number)] = {"device_name": item["DeviceName"]}
        for member in SETTING_READS.get(kind, ()):
            try:
                value = await local_indi.get(local_indi.URL, f"/devices/{kind}/{number}/{member}")
            except (ValueError, KeyError):
                continue
            if value is not None:
                settings[member] = value
        if kind == "filterwheel" and settings.get("filtersettings"):
            filters = data["centering"]["filters"]
            for index, slot in enumerate(settings["filtersettings"]):
                filters.setdefault(str(index), {})["narrowband"] = slot["narrowband"]
        if kind == "camera":
            setpoint = acquisition.Camera(local_indi.URL, number).saved_setpoint()
            if setpoint is not None and item.get("CanSetTemperature"):
                settings["setpoint"] = setpoint
    return data


async def save_profile(profile, ident=None):
    previous = None
    if ident is not None:
        with connection() as db:
            row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (ident,)).fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        previous = json.loads(row[0])
    data = await capture_profile(profile, previous)
    record = (profile.name.strip(), json.dumps(data))
    if not record[0]:
        raise HTTPException(422, "Enter a profile name")
    try:
        with connection() as db:
            if ident is None:
                ident = db.execute("INSERT INTO rig_profiles(name,configuration) VALUES(?,?)", record).lastrowid
            else:
                db.execute("BEGIN IMMEDIATE")
                latest = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (ident,)).fetchone()
                if latest:
                    data["preferences"] = json.loads(latest[0]).get("preferences", {})
                    record = (record[0], json.dumps(data))
                updated = db.execute("UPDATE rig_profiles SET name=?,configuration=? WHERE id=?", (*record, ident))
                if not updated.rowcount:
                    raise HTTPException(404, "Profile not found")
            db.execute("INSERT OR REPLACE INTO app_metadata VALUES('observatory_location',?)", (profile.location.model_dump_json(),))
            if data["guiding_profile_id"] and profile.guide_scope_id:
                scope = db.execute("SELECT category,properties FROM equipment WHERE id=?", (profile.guide_scope_id,)).fetchone()
                optics = (db.execute("SELECT category,properties FROM equipment WHERE id=?", (profile.telescope_id,)).fetchone()
                          if scope and scope["category"] == "OAG" else scope)
                focal_length = json.loads(optics["properties"]).get("focal_length_mm") if optics else None
                if scope and scope["category"] == "OAG" and isinstance(focal_length,(int,float)):
                    focal_length *= profile.optical_multiplier
                if isinstance(focal_length,(int,float)) and 0 < focal_length <= 20000:
                    db.execute("""UPDATE guide_profiles SET settings=json_set(settings,'$.focal_length',?),modified=?
                                  WHERE id=? AND json_extract(settings,'$.focal_length') IS NOT ?""",
                               (focal_length,time.time(),data["guiding_profile_id"],focal_length))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "A profile already uses that name. Select it and choose Edit profile.") from exc
    return {"id": ident, "name": record[0], **data}


PREFERENCE_KEYS = {
    "astroapp.focus.settings", "astroapp.refocus.settings", "astroapp.capture.target",
    "astroapp.capture.camera", "astroapp.survey-source", "astroapp.mount.zone",
    "astroapp.mount.dst", "astroapp.mount.manual", "astroapp.fullMoonAvoidance", "astroapp.moonSeparation",
    "astroapp.target-field-fill", "astroapp.guiding.current-pier", "astroapp.favorite-objects",
    "astroapp.planner.framing", "astroapp.visibility.settings", "astroapp.camera-angle.settings",
    "astroapp.video.settings", "astroapp.framing.settings", "astroapp.goto.settings",
    "astroapp.comet.settings", "astroapp.polar.settings",
}


def valid_preference(key):
    return key in PREFERENCE_KEYS or key.startswith(("astroapp.exposure-groups.", "astroapp.projects.", "astroapp.capture.filter.", "astroapp.capture.camera."))


@router.get("/active")
def active_profile():
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key='active_rig_profile'").fetchone()
        ident = int(row[0]) if row else None
    return next((profile for profile in profiles() if profile["id"] == ident), None)


@router.put("/active")
def select_active(ident: int = Body(embed=True)):
    with connection() as db:
        if not db.execute("SELECT 1 FROM rig_profiles WHERE id=?", (ident,)).fetchone():
            raise HTTPException(404, "Profile not found")
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('active_rig_profile',?)", (str(ident),))
    return active_profile()


@router.put("/{ident:int}/preferences")
def save_preferences(ident: int, values: dict[str, str] = Body()):
    if len(values) > 100 or any(not valid_preference(key) or len(value) > 500_000 for key, value in values.items()):
        raise HTTPException(422, "Invalid profile preferences")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise HTTPException(404, "Profile not found")
        config = json.loads(row[0])
        preferences = config.setdefault("preferences", {})
        preferences.update(values)
        db.execute("UPDATE rig_profiles SET configuration=? WHERE id=?", (json.dumps(config), ident))
    return {"preferences": preferences}


@router.post("",status_code=201)
async def add_profile(profile: Profile):
    return await save_profile(profile)


@router.put("/{ident:int}")
async def edit_profile(ident: int, profile: Profile):
    return await save_profile(profile, ident)


@router.put("/{ident:int}/devices")
async def save_profile_devices(ident: int, body: DeviceProfile):
    async with acquisition.coordinator.controls:
        if acquisition.coordinator.active or acquisition.coordinator.mount_job:
            raise HTTPException(409, "Wait for the current hardware operation before saving device settings")
        with connection() as db:
            row = db.execute("SELECT name,configuration FROM rig_profiles WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise HTTPException(404, "Select an existing profile in Profile management")
        config = json.loads(row["configuration"])
        profile = Profile.model_validate({**config, **body.model_dump(), "name": row["name"]})
        return await save_profile(profile, ident)


@router.delete("/{ident:int}", status_code=204)
def delete_profile(ident: int):
    with connection() as db:
        if not db.execute("DELETE FROM rig_profiles WHERE id=?", (ident,)).rowcount:
            raise HTTPException(404, "Profile not found")
        db.execute("DELETE FROM app_metadata WHERE key='active_rig_profile' AND value=?", (str(ident),))


@router.put("/{ident:int}/guide-rate")
def save_guide_rate(ident: int, rate: Literal[.25,.5,.75,1.] = Body(embed=True)):
    update_profile_settings(ident, guide_rate=rate)
    return {"rate": rate}


@router.put("/{ident:int}/planner")
def save_planner(ident: int, planner: dict):
    update_profile_settings(ident, planner=planner)
    return {"planner": planner}


def update_profile_settings(ident, **values):
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (ident,)).fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        config = json.loads(row[0])
        config.update(values)
        db.execute("UPDATE rig_profiles SET configuration=? WHERE id=?", (json.dumps(config), ident))


class ConnectRig(Rig):
    guiding_disabled: bool = False
    location: SiteLocation | None = None
    discover_all: bool = False
    profile_id: int | None = None


async def restore_settings(entry, settings):
    kind, number = entry["DeviceType"], entry["DeviceNumber"]
    url, base = local_indi.URL, f"/devices/{kind}/{number}/"
    if kind == "camera":
        camera = acquisition.Camera(url, number)
        for key in ("gain", "offset"):
            if key in settings and await camera.read(key, optional=True) != settings[key]:
                await camera.write(key, **{key.capitalize(): settings[key]})
        for axis in ("x", "y"):
            member = "bin" + axis
            if member in settings and await camera.read(member, optional=True) != settings[member]:
                await camera.write(member, **{"Bin" + axis.upper(): settings[member]})
        if "setpoint" in settings and await camera.read("cansetccdtemperature", optional=True):
            camera.save_setpoint(max(-15, settings["setpoint"]))
        for key in ("auto_white_balance", "antidew"):
            if isinstance(settings.get(key), bool):
                current = await camera.read(key, optional=True)
                if current is not None and current != settings[key]:
                    await camera.write(key, Enabled=settings[key])
        cooler = settings.get("cooleron")
        if (isinstance(cooler, bool) and await camera.read("canswitchcooler", optional=True)
                and (not cooler or "setpoint" not in settings)
                and await camera.read("cooleron", optional=True) is not cooler):
            await camera.write("cooleron", CoolerOn=cooler)
    elif kind == "filterwheel" and settings.get("names"):
        await local_indi.put(url, base+"names", Names=settings["names"])
        if settings.get("filtersettings"):
            from . import filter_settings
            filter_settings.save(number, settings["filtersettings"])
        offsets = settings.get("focusoffsets")
        if isinstance(offsets, list) and len(offsets) == len(settings["names"]):
            with connection() as db:
                db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                           (f"filter_offsets:{number}",json.dumps(offsets)))
    elif kind == "telescope":
        controls = settings.get("motioncontrols", {})
        mode = controls.get("tracking_mode")
        if mode:
            await local_indi.put(url, base+"trackingmode", Mode=mode)

        slew = next((rate["id"] for rate in controls.get("slew_rates", []) if rate["selected"]), None)
        if slew:
            await local_indi.put(url, base+"manualrate", Rate=slew)


@router.post("/disconnect-all")
async def disconnect_all():
    coordinator = acquisition.coordinator
    url = local_indi.URL
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job or coordinator.video_filterwheel is not None or not await coordinator.accessories_idle():
            raise HTTPException(409, "Wait for active hardware operations to finish")
        try:
            from .guiding import guider
            await guider.stop_capture()
            available = await local_indi.devices(url)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

        return await local_indi.disconnect_devices(url, available)


@router.post("/connect")
async def connect_rig(rig: ConnectRig):
    for role, number in rig.slots.items():
        if dslr.device_is_dslr(number) and (role != "main" or rig.side):
            raise HTTPException(422, "A DSLR or mirrorless camera can only be assigned as the main camera with Side by Side off")
    saved = {}
    if rig.profile_id is not None:
        with connection() as db:
            record = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (rig.profile_id,)).fetchone()
        if not record:
            raise HTTPException(404, "Profile not found")
        saved = json.loads(record[0])
        rig = ConnectRig.model_validate({**saved, "profile_id": rig.profile_id,
                                         "discover_all": rig.discover_all and not saved.get("slots"),
                                         "guiding_disabled": rig.guiding_disabled or saved.get("guiding_disabled", False)})
    async with acquisition.coordinator.controls:
        coordinator = acquisition.coordinator
        if coordinator.active or coordinator.mount_job or coordinator.video_filterwheel is not None or not await coordinator.accessories_idle():
            raise HTTPException(409,"Wait for active hardware operations to finish")
        from .guiding import guider
        if guider.alive:
            raise HTTPException(409,"Stop guiding before reconnecting or switching profiles")
        try:
            slots = {role: number for role, number in rig.slots.items()
                     if role != "guide" or not rig.guiding_disabled}
            only = set(slots.values()) if not rig.discover_all else None
            available = {entry["DeviceNumber"]:entry
                         for entry in await local_indi.refresh_devices(local_indi.URL, only=only)}
        except ValueError as exc:
            raise HTTPException(503,str(exc)) from exc
        errors = {}
        with connection() as db:
            known_names = dict(db.execute("SELECT id,name FROM indi_devices"))
        kept = dict(rig.slots)
        selected = {}
        for role,number in slots.items():
            kind = ROLES[role]
            if number not in available or available[number]["DeviceType"] != kind:
                label = known_names.get(number) or (saved.get("device_settings", {}).get(str(number), {}).get("device_name"))
                device = local_indi.display_name(label) if label else "The assigned device"
                if not rig.discover_all:
                    errors[role] = f"{device} is offline. Attach it and refresh local devices."
                if rig.discover_all:
                    kept.pop(role, None)
            else:
                selected[number] = (available[number],role)
        if rig.discover_all:
            for number,entry in available.items():
                if not rig.guiding_disabled or number != rig.slots.get("guide"):
                    selected.setdefault(number, (entry, entry["DeviceName"]))
        verified = []
        for number,(entry,label) in selected.items():
            kind = entry["DeviceType"]
            path = f"/devices/{kind}/{number}/connected"
            try:
                if kind == "telescope":
                    warnings = await local_indi.put(local_indi.URL, path, Connected=True,
                                                    Location=rig.location.model_dump() if rig.location else None)
                    if warnings:
                        errors[label] = " · ".join(warnings)
                elif not await local_indi.get(local_indi.URL,path):
                    await local_indi.put(local_indi.URL,path,Connected=True)
                if await local_indi.get(local_indi.URL,path) is True:
                    verified.append(entry)
                    if settings := saved.get("device_settings", {}).get(str(number)):
                        await restore_settings(entry, settings)
                    if kind == "camera":
                        await acquisition.restore_camera_setpoint(local_indi.URL, number, (settings or {}).get("cooleron"))
                        if not settings or settings.get("gain") is None:
                            await local_indi.apply_camera_default(local_indi.URL, number, entry)
                    if kind == "telescope" and rig.profile_id is not None:
                        controls = await local_indi.get(local_indi.URL,path.removesuffix("connected")+"motioncontrols")
                        rate = saved.get("guide_rate",.5)
                        if rate in controls["guide_rates"]:
                            await local_indi.put(local_indi.URL,path.removesuffix("connected")+"guiderate", Rate=rate)
                            with connection() as db:
                                db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                                           (f"mount_guide_rate:{number}", str(rate)))
                else:
                    errors[label] = "Driver did not verify the connection"
            except ValueError as exc:
                errors[label] = f"{entry['DeviceName']}: {exc}"
        if rig.discover_all:
            for role,kind in ROLES.items():
                if role == "third" and rig.camera_count == 2:
                    continue
                if role in {"caaSecond","caaThird","guide"} or role in {"second","third"} and not rig.side:
                    continue
                if role not in kept:
                    choices = [item["DeviceNumber"] for item in verified
                               if item["DeviceType"]==kind and item["DeviceNumber"] not in kept.values()]
                    if len(choices)==1:
                        kept[role]=choices[0]
            disconnected = {label: errors[label] for number, (_, label) in selected.items()
                            if label in errors and all(entry["DeviceNumber"] != number for entry in verified)}
            return {"errors":errors,"verified":len(verified),"slots":kept,
                    **({"disconnected": disconnected} if disconnected else {})}
        connected = {entry["DeviceNumber"] for entry in verified}
        return {"errors": errors, "disconnected": {
            role: errors[role] for role, number in slots.items()
            if number not in connected and role in errors
        }}
