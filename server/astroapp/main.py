import logging
import asyncio
import stat
import sqlite3
import os
import platform
import shutil
from typing import Literal
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from . import acquisition, local_indi, astronomy, calculations, catalog, security, sensor_analysis
from contextlib import suppress
from .database import connection, migrate
from .inventory_seed import backfill_verified_optics
from . import __version__


@asynccontextmanager
async def lifespan(app: FastAPI):
    migrate()
    with acquisition.acquire_controller():
        catalog.openngc()
        catalog.sharpless()
        backfill_verified_optics()
        worker = asyncio.create_task(acquisition.coordinator.run())
        hardware = asyncio.create_task(local_indi.run())
        upkeep = asyncio.create_task(automation.run())
        async def discover_serial():
            async with acquisition.coordinator.controls:
                try:
                    await local_indi.scan_serial_at_startup()
                except (OSError, ValueError):
                    logging.getLogger(__name__).exception("Startup serial discovery failed")

        discovery = asyncio.create_task(discover_serial()) if local_indi.serial_inventory() else None
        try:
            yield
        finally:
            if discovery:
                discovery.cancel()
                with suppress(asyncio.CancelledError):
                    await discovery
            upkeep.cancel()
            with suppress(asyncio.CancelledError):
                await upkeep
            worker.cancel()
            await video.shutdown()
            await focus.shutdown()
            await guiding.stop_all()
            with suppress(asyncio.CancelledError):
                await worker
            await acquisition.coordinator.shutdown()
            if local_indi.client:
                local_indi.client.shutdown()
            hardware.cancel()
            with suppress(asyncio.CancelledError):
                await hardware


app = FastAPI(title="AstroApp", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


from . import profiles, polar_refinement, guiding, focus, diagnostic_trace, capture_files, dslr, forecast, comets, video, network, automation
app.include_router(profiles.router)
app.include_router(diagnostic_trace.router)
app.include_router(guiding.router)
app.include_router(focus.router)
app.include_router(sensor_analysis.router)
app.include_router(acquisition.router)
app.include_router(capture_files.router)
app.include_router(forecast.router)
app.include_router(comets.router)
app.include_router(video.router)
app.include_router(astronomy.router)
app.include_router(catalog.router)
app.include_router(network.router)
app.include_router(automation.router)


@app.middleware("http")
async def same_origin(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower():
            return Response("Origin rejected", status_code=403)
    try:
        response = await call_next(request)
    except Exception as exc:
        route = getattr(request.scope.get("route"), "path", None)
        if route and route.startswith("/api/"):
            diagnostic_trace.record("api", "error", method=request.method, route=route,
                                    error=type(exc).__name__)
        raise
    route = getattr(request.scope.get("route"), "path", None)
    if route and route.startswith("/api/") and (
            request.method != "GET" or response.status_code >= 400):
        diagnostic_trace.record("api", "response", method=request.method, route=route,
                                status=response.status_code)
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob: https://clearoutside.com; style-src 'self' 'unsafe-inline'; "
        "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cache-Control"] = "no-store"
    return response


class Login(BaseModel):
    username: str = Field(default="admin", min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=1024)


@app.get("/api/status")
def status():
    with connection() as db:
        configured = db.execute("SELECT 1 FROM administrators").fetchone() is not None
        bypass = security.login_bypass_enabled(db)
    return {"configured": configured, "version": __version__, "login_bypass": bypass}


@app.post("/api/login")
def login(data: Login, response: Response, request: Request):
    credentials = security.credentials(data.username)
    if not credentials or not security.verify(credentials[2], data.password):
        raise HTTPException(401, "Invalid credentials or administrator not configured")
    set_session_cookie(response, request, security.create_session(credentials[0]))
    return {"ok": True}


def set_session_cookie(response, request, token):
    response.set_cookie("astro_session", token, httponly=True, secure=request.url.scheme == "https" or os.environ.get("ASTROAPP_SECURE_COOKIE") == "1", samesite="strict", max_age=43200, path="/")


@app.post("/api/login/bypass")
def bypass_login(response: Response, request: Request):
    set_session_cookie(response, request, security.create_session(bypass=True))
    return {"ok": True}


class ServerPowerRequest(BaseModel):
    action: Literal["poweroff", "reboot"]
    confirmed: bool


@app.post("/api/settings/server-power", dependencies=[Depends(diagnostic_trace.administrator)])
async def server_power(body: ServerPowerRequest):
    if not body.confirmed:
        raise HTTPException(400, "Confirm the server power action first")
    async with acquisition.coordinator.controls:
        if acquisition.usb_transfer.get("state") in {"moving", "cancelling"}:
            raise HTTPException(409, "Wait for the file transfer to finish or cancel it first")
        if acquisition.coordinator.powering_off:
            raise HTTPException(409, "A server power action is already in progress")
        acquisition.coordinator.powering_off = True
        try:
            await acquisition.poweroff_service(action=body.action)
        except (OSError, ValueError) as exc:
            acquisition.coordinator.powering_off = False
            raise HTTPException(503, str(exc)) from exc
    return {"requested": body.action}


class LoginBypass(BaseModel):
    enabled: bool


@app.put("/api/settings/login-bypass")
def update_login_bypass(data: LoginBypass, digest=Depends(security.require_session)):
    caller = security.session(digest)
    if not caller or caller["role"] != "administrator":
        raise HTTPException(403, "Administrator permission required")
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES('login_bypass',?)",
                   ("1" if data.enabled else "0",))
        signed_out = False
        if not data.enabled:
            signed_out = db.execute(
                "SELECT 1 FROM sessions WHERE token_hash=? AND login_bypass=1", (digest,)).fetchone() is not None
            db.execute("DELETE FROM sessions WHERE login_bypass=1")
    return {"enabled": data.enabled, "signed_out": signed_out}


@app.post("/api/logout")
def logout(response: Response, digest=Depends(security.require_session)):
    with connection() as db:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (digest,))
    response.delete_cookie("astro_session", path="/")
    return {"ok": True}


@app.get("/api/me")
def me(digest=Depends(security.require_session)):
    account = security.session(digest)
    if not account:
        raise HTTPException(401, "Session expired")
    return {"role": account["role"], "username": account["username"]}


class Account(Login):
    username: str = Field(pattern=r"^[a-zA-Z0-9_.-]{2,40}$")
    password: str = Field(min_length=12, max_length=1024)
    role: Literal["viewer", "operator"]


@app.get("/api/accounts")
def accounts(digest=Depends(security.require_session)):
    caller = security.session(digest)
    if not caller or caller["role"] != "administrator":
        raise HTTPException(403, "Administrator permission required")
    with connection() as db:
        return [dict(row) for row in db.execute("SELECT id, username, role FROM accounts ORDER BY username")]


@app.post("/api/accounts", status_code=201)
def create_account(data: Account, _=Depends(security.require_session)):
    import sqlite3
    if data.username.lower() == "admin":
        raise HTTPException(409, "Username is reserved")
    password_hash = security.hasher.hash(data.password)
    try:
        with connection() as db:
            result = db.execute("INSERT INTO accounts(username,role,password_hash) VALUES(?,?,?)",
                                (data.username, data.role, password_hash))
            return {"id": result.lastrowid}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Username already exists") from exc


@app.delete("/api/accounts/{account_id}", status_code=204)
def remove_account(account_id: int, _=Depends(security.require_session)):
    with connection() as db:
        result = db.execute("DELETE FROM accounts WHERE id=?", (account_id,))
        if not result.rowcount:
            raise HTTPException(404, "Account not found")


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=1024)


@app.post("/api/account/password")
def change_password(data: PasswordChange, digest=Depends(security.require_session)):
    account = security.session(digest)
    if not account:
        raise HTTPException(401, "Session expired")
    credentials = security.credentials(account["username"])
    if not credentials or not security.verify(credentials[2], data.current_password):
        raise HTTPException(401, "Current password is incorrect")
    password_hash = security.hasher.hash(data.new_password)
    with connection() as db:
        if account["account_id"] is None:
            changed = db.execute("UPDATE administrators SET password_hash=? WHERE id=1 AND password_hash=?",
                                 (password_hash, credentials[2]))
        else:
            changed = db.execute("UPDATE accounts SET password_hash=? WHERE id=? AND password_hash=?",
                                 (password_hash, account["account_id"], credentials[2]))
        if not changed.rowcount:
            raise HTTPException(409, "Credentials changed concurrently")
        db.execute("DELETE FROM sessions WHERE account_id IS ? AND token_hash <> ?", (account["account_id"], digest))
    return {"changed": True}



class Equipment(BaseModel):
    category: str = Field(min_length=1, max_length=80)
    manufacturer: str = Field(default="", max_length=120)
    model: str = Field(min_length=1, max_length=160)
    properties: dict = Field(default_factory=dict)


def equipment_properties(item):
    import json
    properties = dict(item.properties)
    if "narrowband" in properties and not isinstance(properties["narrowband"], bool):
        raise HTTPException(422, "Narrowband must be true or false")
    if "antidew" in properties and not isinstance(properties["antidew"], bool):
        raise HTTPException(422, "Anti-dew capability must be true or false")
    for key in ("aperture_mm","focal_length_mm","pixel_um","sensor_width_mm","sensor_height_mm","multiplier"):
        value=properties.get(key)
        if value is not None:
            import math
            try:
                positive=float(value)
                if isinstance(value,bool) or not math.isfinite(positive) or positive<=0:
                    raise ValueError()
            except (ValueError,TypeError,OverflowError) as exc:
                raise HTTPException(422,f"{key.replace('_',' ')} must be positive") from exc
            properties[key]=positive
    if item.category.lower() == "telescope":
        aperture = properties.get("aperture_mm")
        focal = properties.get("focal_length_mm")
        properties.pop("derived", None)
        if aperture is not None and focal is not None:
            properties["derived"] = calculations.telescope(aperture,focal)
    try:
        return json.dumps(properties, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, "Equipment properties contain unsupported values") from exc


@app.get("/api/equipment")
def equipment(_=Depends(security.require_session)):
    import json
    with connection() as db:
        return [{**dict(row), "properties": json.loads(row["properties"])} for row in db.execute("SELECT * FROM equipment ORDER BY category,model,id")]


@app.post("/api/equipment", status_code=201)
def add_equipment(item: Equipment, _=Depends(security.require_session)):
    try:
        with connection() as db:
            cursor = db.execute("INSERT INTO equipment(category,manufacturer,model,properties) VALUES(?,?,?,?)", (item.category.strip(), item.manufacturer.strip(), item.model.strip(), equipment_properties(item)))
            return {"id": cursor.lastrowid}
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "This equipment model already exists in the database") from exc



@app.post("/api/equipment/import-initial", status_code=201)
def import_initial_inventory(_=Depends(security.require_session)):
    import json
    from .inventory_seed import ITEMS, verified_optics
    with connection() as db:
        if db.execute("SELECT 1 FROM app_metadata WHERE key='initial_inventory_imported'").fetchone():
            raise HTTPException(409, "Initial inventory has already been imported")
        inserted = db.executemany("INSERT OR IGNORE INTO equipment(category,manufacturer,model,properties) VALUES(?,?,?,?)",
                       [(*item,json.dumps(verified_optics(item[1],item[2]))) for item in ITEMS])
        db.execute("INSERT INTO app_metadata(key,value) VALUES('initial_inventory_imported','1')")
    return {"imported": inserted.rowcount}


@app.put("/api/equipment/{item_id}")
def update_equipment(item_id: int, item: Equipment, _=Depends(security.require_session)):
    try:
        with connection() as db:
            result = db.execute("UPDATE equipment SET category=?, manufacturer=?, model=?, properties=? WHERE id=?", (item.category.strip(), item.manufacturer.strip(), item.model.strip(), equipment_properties(item), item_id))
            if not result.rowcount:
                raise HTTPException(404, "Equipment not found")
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "This equipment model already exists in the database") from exc
    return {"ok": True}



@app.delete("/api/equipment/{item_id}")
def delete_equipment(item_id: int, _=Depends(security.require_session)):
    with connection() as db:
        if not db.execute("DELETE FROM equipment WHERE id=?", (item_id,)).rowcount:
            raise HTTPException(404, "Equipment not found")
    return {"ok": True}


class TelescopeInput(BaseModel):
    aperture_mm: float = Field(gt=0, allow_inf_nan=False)
    focal_length_mm: float = Field(gt=0, allow_inf_nan=False)


class SamplingInput(BaseModel):
    pixel_um: float = Field(gt=0, allow_inf_nan=False)
    focal_mm: float = Field(gt=0, allow_inf_nan=False)
    binning: int = Field(ge=1, le=16)
    multiplier: float = Field(gt=0, allow_inf_nan=False)
    fwhm_arcsec: float = Field(gt=0, allow_inf_nan=False)


class GuideInput(BaseModel):
    main_scale: float = Field(gt=0, allow_inf_nan=False)
    guide_pixel_um: float = Field(gt=0, allow_inf_nan=False)
    guide_focal_mm: float = Field(gt=0, allow_inf_nan=False)
    maximum_ratio: float = Field(gt=0, allow_inf_nan=False)
    binning: int = Field(ge=1, le=16)


@app.post("/api/calculations/telescope")
def calc_telescope(data: TelescopeInput, _=Depends(security.require_session)):
    return calculations.telescope(**data.model_dump())


@app.post("/api/calculations/sampling")
def calc_sampling(data: SamplingInput, _=Depends(security.require_session)):
    return calculations.sampling(**data.model_dump())


@app.post("/api/calculations/guiding")
def calc_guiding(data: GuideInput, _=Depends(security.require_session)):
    return calculations.guiding(**data.model_dump())


class FovInput(BaseModel):
    sensor_width_mm: float = Field(gt=0, allow_inf_nan=False)
    sensor_height_mm: float = Field(gt=0, allow_inf_nan=False)
    focal_mm: float = Field(gt=0, allow_inf_nan=False)


class ExposureInput(BaseModel):
    source_e_per_s: float = Field(gt=0, allow_inf_nan=False)
    background_e_per_pixel_s: float = Field(gt=0, allow_inf_nan=False)
    dark_e_per_pixel_s: float = Field(ge=0, allow_inf_nan=False)
    read_noise_e: float = Field(gt=0, allow_inf_nan=False)
    n_pix: int = Field(gt=0)
    exposure_s: float = Field(gt=0, allow_inf_nan=False)
    total_s: float = Field(gt=0, allow_inf_nan=False)
    overhead_s: float = Field(ge=0, allow_inf_nan=False)
    factor: float = Field(gt=0, allow_inf_nan=False)


@app.post("/api/calculations/fov")
def calc_fov(data: FovInput, _=Depends(security.require_session)):
    return calculations.field_of_view(**data.model_dump())


@app.post("/api/calculations/exposure")
def calc_exposure(data: ExposureInput, _=Depends(security.require_session)):
    try:
        return calculations.exposure_estimate(**data.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class Server(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=1, max_length=512)


@app.get("/api/servers")
def servers(_=Depends(security.require_session)):
    with connection() as db:
        return [dict(row) for row in db.execute("SELECT id,name,url FROM servers WHERE url=?",(local_indi.URL,))]


@app.get("/api/local/dslr-support")
async def dslr_support(_=Depends(security.require_session)):
    return await asyncio.to_thread(dslr.support)


@app.post("/api/profiles/refresh-local-devices")
async def refresh_local_devices(_=Depends(security.require_session)):
    path = "/run/astroapp-indi/dslr-control"
    async with acquisition.coordinator.controls:
        from .guiding import guider
        coordinator = acquisition.coordinator
        if coordinator.active or coordinator.previews or coordinator.mount_job or guider.alive or not await coordinator.accessories_idle():
            raise HTTPException(409, "Wait for hardware operations to finish before refreshing local devices")
        try:
            backend = local_indi.service(local_indi.URL)
            in_use = set()
            for device in backend.values():
                if device.enable and local_indi.device_connected(device):
                    with suppress(local_indi.Unsupported):
                        in_use.add(local_indi.value(device,"DRIVER_INFO","DRIVER_EXEC"))
            installed = (
                "indi_asi_ccd", "indi_asi_focuser", "indi_asi_wheel", "indi_asi_rotator",
                "indi_playerone_ccd", "indi_toupcam_ccd", "indi_toupcam_wheel",
                "indi_svbony_ccd", "indi_svbonycam_ccd", "indi_qhy_ccd", *dslr.DRIVERS,
            )
            wheel = Path("/usr/local/libexec/astroapp/indi_playerone_wheel")
            if not wheel.is_file():
                wheel = Path("/usr/bin/indi_playerone_wheel")
            paths = [*map(Path, (f"/usr/bin/{name}" for name in installed)), wheel]
            idle = [driver for driver in paths if driver.is_file() and driver.name not in in_use and str(driver) not in in_use]
            if idle:
                flags = os.O_WRONLY | os.O_NONBLOCK | os.O_NOFOLLOW
                fd = os.open(path, flags)
                try:
                    if not stat.S_ISFIFO(os.fstat(fd).st_mode):
                        raise OSError("Invalid INDI driver control pipe")
                    commands = "".join(f"{action} {driver}\n"
                                       for action in ("stop", "start") for driver in idle)
                    os.write(fd, commands.encode())
                finally:
                    os.close(fd)
                await asyncio.sleep(1)
            return {"devices": await local_indi.refresh_devices(local_indi.URL)}
        except (OSError, ValueError) as exc:
            raise HTTPException(503, "The local INDI discovery service is unavailable") from exc


@app.get("/api/local/serial-ports")
def serial_ports(_=Depends(security.require_session)):
    return sorted(local_indi.preferred_serial_link(links) for links in local_indi.serial_inventory().values())


@app.get("/api/local/serial-driver-options")
async def serial_driver_options(_=Depends(security.require_session)):
    try:
        all_devices = await local_indi.devices(local_indi.URL)
        present = {entry["DeviceNumber"] for entry in await local_indi.present_devices(local_indi.URL)}
        return [entry for entry in all_devices if entry["SerialConfigurable"]
                and entry["DeviceType"] in {"telescope","focuser","switch"}
                and entry["DeviceNumber"] not in present and not entry["Connected"]]
    except ValueError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/api/servers/{server_id}/devices")
async def server_devices(server_id: int, _=Depends(security.require_session)):
    try:
        return {"devices":await local_indi.present_devices(acquisition.server_url(server_id))}
    except ValueError as exc:
        raise HTTPException(503,str(exc)) from exc


READABLE = {
    "camera": ("connected", "camerastate", "ccdtemperature", "cooleron", "coolerpower", "coolingsetpoint", "imageready",
               "cansetccdtemperature", "canswitchcooler", "cfapattern", "auto_white_balance", "antidew", "isochoices", "canabortexposure", "gain", "offset", "binx", "biny", "camerasizex", "camerasizey", "pixelsizex", "pixelsizey"),
    "telescope": ("connected", "rightascension", "declination", "altitude", "azimuth", "tracking", "motioncontrols", "slewing", "atpark", "canpark"),
    "focuser": ("connected", "position", "ismoving", "canstop", "temperature", "absolute", "maxstep", "maxincrement"),
    "filterwheel": ("connected", "position", "names", "filtersettings"),
    "rotator": ("connected", "position", "ismoving"),
    "dome": ("connected", "azimuth", "shutterstatus", "slewing"),
    "switch": ("connected", "serialport", "powerstatus"),
    "covercalibrator": ("connected", "coverstate", "calibratorstate", "brightness"),
    "observingconditions": ("connected", "temperature", "humidity", "pressure", "dewpoint", "windspeed",
                            "winddirection", "rainrate", "cloudcover", "skybrightness"),
    "safetymonitor": ("connected", "issafe"),
}
@app.get("/api/servers/{server_id}/devices/{device_type}/{number}")
async def device_readings(server_id: int, device_type: str, number: int, _=Depends(security.require_session)):
    from datetime import datetime, timezone
    if device_type not in READABLE or number < 0:
        raise HTTPException(404, "Unknown device")
    with connection() as db:
        row = db.execute("SELECT url FROM servers WHERE id=?", (server_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Server not found")
    async def read(member):
        if member == "coolingsetpoint":
            try:
                supported = await local_indi.get(row[0], f"/devices/camera/{number}/cansetccdtemperature")
            except ValueError:
                supported = False
            if not supported:
                return {"value": None, "error": None}
            with connection() as db:
                saved = db.execute("SELECT setpoint FROM camera_cooling_settings WHERE camera_id=?", (number,)).fetchone()
            return {"value": saved[0] if saved else None, "error": None}
        try:
            return {"value": await local_indi.get(row[0], f"/devices/{device_type}/{number}/{member}"), "error": None}
        except Exception as exc:
            return {"value": None, "error": str(exc)}
    members = ("interfaceversion", *READABLE[device_type])
    results = await asyncio.gather(*(read(member) for member in members))
    return {"observed_at": datetime.now(timezone.utc).isoformat(), "readings": dict(zip(members, results))}


@app.get("/api/diagnostics")
def diagnostics(_=Depends(security.require_session)):
    images = acquisition.roots()[0]
    disk = images
    while not disk.exists() and disk != disk.parent:
        disk = disk.parent
    total, used, free = shutil.disk_usage(disk)
    with connection() as db:
        version = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
    try:
        operating_system = platform.freedesktop_os_release()["PRETTY_NAME"]
    except (OSError, KeyError):
        operating_system = platform.system()
    journal = "/var/log/journal" if Path("/var/log/journal").is_dir() else "/run/log/journal"
    return {"server_logs": journal + " · journalctl -u astroapp", "disk_total": total, "disk_used": used, "disk_free": free,
            "solver_installed": shutil.which("solve-field") is not None, "status": "online",
            "system": operating_system, "architecture": platform.machine(), "version": __version__,
            "database_schema": version, "load_average_1m": os.getloadavg()[0]}


@app.websocket("/api/events")
async def events(ws: WebSocket):
    import hashlib, time
    origin = ws.headers.get("origin")
    if origin and urlsplit(origin).netloc.lower() != ws.headers.get("host", "").lower():
        await ws.close(code=1008); return
    token = ws.cookies.get("astro_session", "")
    with connection() as db:
        valid = db.execute("SELECT 1 FROM sessions WHERE token_hash=? AND expires>?", (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
    if not valid:
        await ws.close(code=1008); return
    await ws.accept()
    try:
        while True:
            with connection() as db:
                valid = db.execute("SELECT 1 FROM sessions WHERE token_hash=? AND expires>?", (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
            if not valid:
                await ws.close(code=1008); return
            await ws.send_json({"type": "server_status", "data": {**diagnostics(), "acquisition": acquisition.status()}})
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=3)
            except asyncio.TimeoutError:
                pass
    except WebSocketDisconnect:
        pass


frontend = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if frontend.is_dir():
    app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")
    @app.get("/favicon.png", include_in_schema=False)
    def favicon():
        return FileResponse(frontend / "favicon.png", media_type="image/png")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(frontend / "index.html")
