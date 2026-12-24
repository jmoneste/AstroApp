"""Wi-Fi and hotspot controls, forwarded to the root astroapp-network service."""
import asyncio
import json
import os
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import security
from .diagnostic_trace import administrator

router = APIRouter(prefix="/api/network")


def socket_path():
    return os.environ.get("ASTROAPP_NETWORK_SOCKET", "/run/astroapp-network/control.sock")


async def request(action, *, timeout=45, **parameters):
    writer = None
    try:
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_unix_connection(socket_path(), limit=2**20)
            writer.write(json.dumps({"action": action, **parameters}).encode()+b"\n")
            await writer.drain()
            reply = json.loads(await reader.readline())
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "The network service is not running on the server") from exc
    finally:
        if writer:
            writer.close()
    if not reply.get("ok"):
        raise HTTPException(409, reply.get("error", "The network change was refused"))
    return reply["result"]


@router.get("")
async def status(digest=Depends(security.require_session)):
    try:
        result = await request("status", timeout=20)
    except HTTPException as exc:
        return {"available": False, "reason": exc.detail}
    account = security.session(digest)
    if not account or account["role"] != "administrator":
        result.get("hotspot", {}).pop("password", None)
    return result


@router.get("/scan", dependencies=[Depends(administrator)])
async def scan():
    return await request("scan")


class Join(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    password: str | None = Field(default=None, min_length=8, max_length=63)
    hidden: bool = False


@router.post("/connect", status_code=202, dependencies=[Depends(administrator)])
async def connect(body: Join):
    return await request("connect", **body.model_dump())


@router.delete("/saved/{ident}", dependencies=[Depends(administrator)])
async def forget(ident: str):
    return await request("forget", uuid=ident)


class Hotspot(BaseModel):
    ssid: str = Field(min_length=1, max_length=32)
    password: str = Field(min_length=8, max_length=63)
    auto: bool = True


@router.put("/hotspot", dependencies=[Depends(administrator)])
async def hotspot_settings(body: Hotspot):
    return await request("hotspot-settings", **body.model_dump())


@router.post("/hotspot/{action}", status_code=202, dependencies=[Depends(administrator)])
async def hotspot(action: str):
    if action not in {"start", "stop"}:
        raise HTTPException(404, "Unknown hotspot action")
    return await request(f"hotspot-{action}")


def require_idle_equipment():
    """Changing the clock mid-plan would shift exposure times and the meridian flip."""
    from .acquisition import coordinator
    from .guiding import guider
    from .video import run as video_run
    if coordinator.active or coordinator.mount_job or guider.alive or (video_run.task and not video_run.task.done()):
        raise HTTPException(409, "Stop imaging, guiding and video before setting the clock")


@router.get("/clock", dependencies=[Depends(security.require_session)])
async def clock():
    return await request("clock", timeout=10)


class ClockSource(BaseModel):
    """The browser's time, or none to use the GPS receiver."""
    epoch: float | None = Field(default=None, allow_inf_nan=False)


@router.post("/clock", dependencies=[Depends(administrator)])
async def set_clock(body: ClockSource):
    require_idle_equipment()
    epoch = body.epoch
    if epoch is None:
        from .astronomy import gps_fix
        fix = await gps_fix()
        try:
            epoch = datetime.fromisoformat(fix["time"]).timestamp()
        except (KeyError, TypeError, ValueError) as exc:
            raise HTTPException(503, "The GPS receiver has no time yet") from exc
    return await request("clock-set", epoch=epoch, timeout=10)


@router.get("/vpn", dependencies=[Depends(administrator)])
async def vpn():
    return await request("vpn", timeout=25)


@router.post("/vpn/{action}", dependencies=[Depends(administrator)])
async def change_vpn(action: str):
    if action not in {"connect", "disconnect"}:
        raise HTTPException(404, "Unknown VPN action")
    return await request(f"vpn-{action}")
