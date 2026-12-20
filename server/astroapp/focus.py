"""Manual focus previews and bounded single-star autofocus."""
import asyncio
import json
import math
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from . import diagnostic_trace
from . import acquisition, guiding, local_indi
from .guide_measurements import guide_stars
from .images import jpeg_preview, bayer_at_origin, preview_white_balance_enabled
from .security import require_session

router = APIRouter(prefix="/api/focus", dependencies=[Depends(require_session)])


class FocusCommand(BaseModel):
    server: int = Field(ge=1)
    camera: int = Field(ge=1)
    focuser: int | None = Field(default=None,ge=1)
    action: Literal["preview","loop","move","goto","autofocus","backlash"]
    exposure: float = Field(default=2,ge=.05,le=30)
    step: int = Field(default=50,ge=1,le=10000)
    initial_steps: int = Field(default=4,ge=1,le=8)
    backlash: int = Field(default=0,ge=0,le=10000)
    limit: int | None = Field(default=None,ge=1)
    direction: Literal[-1,1] = 1
    position: int | None = Field(default=None,ge=0)
    star_x: float | None = Field(default=None,ge=0)
    star_y: float | None = Field(default=None,ge=0)


@dataclass
class FocusRun:
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    image: bytes | None = None
    star_image: bytes | None = None
    queued_position: int | None = None
    state: dict = field(default_factory=dict)


run = FocusRun()


def focus_stars(data, maximum):
    if data.ndim==3:
        data = data.mean(axis=-1)
    return guide_stars(data,maximum,hfd_min=.8,hfd_max=35,aperture=20,limit=30)


def focus_minimum(samples):
    ordered = sorted(samples,key=lambda row:row["position"])
    best = min(range(len(ordered)),key=lambda i:(ordered[i]["hfd"],-ordered[i]["roundness"]))
    if best<2 or best>len(ordered)-3:
        return None
    center=ordered[best]
    neighbors=ordered[best-2:best+3]
    if min(neighbors[0]["hfd"],neighbors[-1]["hfd"]) <= center["hfd"]*1.08:
        return None
    positions=np.array([row["position"]-center["position"] for row in neighbors])
    sizes=np.array([row["hfd"] for row in neighbors])
    a,b,_=np.polyfit(positions,sizes,2)
    offset=-b/(2*a) if a>0 else 0
    if not positions[1]<=offset<=positions[3]:
        offset=0
    return round(center["position"]+offset)


def backlash_minimum(samples):
    """Fit a hyperbolic HFD curve and reject unbracketed/noisy minima."""
    from scipy.optimize import least_squares

    ordered = sorted(samples, key=lambda row: row["position"])
    if focus_minimum(ordered) is None:
        raise ValueError("Backlash sweep did not bracket focus. Adjust the autofocus step size and try again.")
    x = np.array([row["position"] for row in ordered], dtype=float)
    y = np.array([row["hfd"] for row in ordered], dtype=float)
    step = float(np.median(np.diff(x)))
    center = x[np.argmin(y)]
    xx = (x-center)/step
    def residual(params):
        minimum, slope, offset = params
        return np.sqrt(minimum**2 + (slope*(xx-offset))**2)-y
    fit = least_squares(residual, [min(y), max(.1, (max(y)-min(y))/4), 0.],
                        bounds=([.1, .001, xx[1]], [max(y), 100., xx[-2]]),
                        loss="soft_l1", f_scale=.15)
    error = float(np.sqrt(np.mean(fit.fun**2)))
    if not fit.success or error > max(.25, .2*(max(y)-min(y))):
        raise ValueError("Backlash sweep is too noisy to measure reliably")
    return float(center+fit.x[2]*step), error


def measure_backlash(outward, inward, step):
    first, first_error = backlash_minimum(outward)
    second, second_error = backlash_minimum(inward)
    measured = abs(first-second)
    # Overshoot with a small measurement margin to engage the same gear face.
    recommended = math.ceil(measured + max(1., step*.15))
    if recommended > 10000:
        raise ValueError("Measured backlash exceeds the supported compensation range")
    return {"steps": round(measured, 2), "recommended": recommended,
            "outward_minimum": round(first, 2), "inward_minimum": round(second, 2),
            "fit_error": round(max(first_error,second_error), 3)}


class FocusDevice:
    def __init__(self, url, number, user_limit):
        self.url,self.base,self.user_limit=url,f"/devices/focuser/{number}/",user_limit

    async def read(self, member, optional=False):
        try:
            return await local_indi.get(self.url,self.base+member)
        except local_indi.Unsupported:
            if not optional:
                raise
            return None

    async def initialize(self):
        if not await self.read("connected") or not await self.read("absolute") or await self.read("ismoving"):
            raise ValueError("Connect an idle focuser with absolute position control")
        self.maximum=int(await self.read("maxstep"))
        self.increment=int(await self.read("maxincrement"))
        if self.user_limit is not None:
            self.maximum=min(self.maximum,self.user_limit)
        if self.increment<1:
            raise ValueError("Focuser does not report a valid move increment")
        return int(await self.read("position"))

    async def move(self,target,stop):
        if not 0<=target<=self.maximum:
            raise ValueError("Focus target exceeds the selected travel limit")
        while True:
            acquisition.motion.ensure_not_cancelled(stop)
            current=int(await self.read("position"))
            if current==target:
                return
            next_position=current+max(-self.increment,min(self.increment,target-current))
            await local_indi.put(self.url,self.base+"move",Position=next_position)
            deadline=time.monotonic()+45
            while await self.read("ismoving") or int(await self.read("position"))!=next_position:
                if stop.is_set() and await self.read("canstop", optional=True):
                    await local_indi.put(self.url, self.base+"halt")
                    while await self.read("ismoving") and time.monotonic()<deadline:
                        await asyncio.sleep(.1)
                    if await self.read("ismoving"):
                        raise ValueError("The focuser did not confirm it stopped")
                    acquisition.motion.ensure_not_cancelled(stop)
                if time.monotonic()>deadline:
                    raise ValueError("The focuser did not reach the requested position")
                await asyncio.sleep(.1)


def update(**fields):
    run.state.update(fields)


async def execute(command,camera,focuser,origin,geometry,session=None):
    interactive = session is None
    focus_run = run if interactive else session
    update = focus_run.state.update
    width,height,maximum,bayer=geometry
    star_position=(command.star_x,command.star_y) if command.star_x is not None and command.star_y is not None else None
    samples=[]
    moved=False

    async def capture(position, strict=False):
        nonlocal star_position
        acquisition.motion.ensure_not_cancelled(focus_run.stop)
        update(state="Exposing",position=position)
        await camera.write("startexposure",Duration=command.exposure,Light=True,FrameType="Light")
        try:
            deadline=time.monotonic()+command.exposure+30
            while not await camera.read("imageready"):
                acquisition.motion.ensure_not_cancelled(focus_run.stop)
                if time.monotonic()>deadline or await camera.read("camerastate")==5:
                    raise ValueError("Focus exposure did not finish")
                await asyncio.sleep(.1)
            pixels=await local_indi.camera_image(camera.url,camera.base+"imagearray",width,height,maximum)
        except BaseException:
            with suppress(ValueError,OSError):
                if await camera.read("canabortexposure",optional=True):
                    await camera.write("abortexposure")
            raise
        # Use bounded cutouts for photometry. Search the central field initially, then follow the same star.
        cx,cy=star_position or (width/2,height/2)
        radius=112 if star_position else 640
        left,top=max(0,int(cx)-radius),max(0,int(cy)-radius)
        crop=pixels[top:min(height,int(cy)+radius),left:min(width,int(cx)+radius)]
        stars=await asyncio.to_thread(focus_stars,crop,maximum) if min(crop.shape[:2])>=42 else []
        for star in stars:
            star["x"]+=left
            star["y"]+=top
        if star_position:
            stars=[star for star in stars if np.hypot(star["x"]-cx,star["y"]-cy)<=30]
            stars.sort(key=lambda star:np.hypot(star["x"]-cx,star["y"]-cy))
        star=stars[0] if star_position and stars else max(stars,key=lambda item:item["snr"]*item["roundness"],default=None)
        if star:
            star_position=(star["x"],star["y"])
        focus_run.star_image=None
        if star and interactive:
            x,y=round(star["x"]),round(star["y"])
            stamp=pixels[max(0,y-22):y+23,max(0,x-22):x+23]
            focus_run.star_image=await asyncio.to_thread(jpeg_preview,stamp,max_width=64,max_height=64,max_adu=maximum)
        if interactive:
            focus_run.image=await asyncio.to_thread(jpeg_preview,pixels,max_width=1400,max_height=1000,bayer=bayer,max_adu=maximum,
                                                       white_balance=bool(bayer or pixels.ndim==3) and preview_white_balance_enabled(command.camera))
        update(star=star,frame=time.time(),width=width,height=height)
        if strict and not star:
            raise ValueError("No usable unsaturated star was found. Focus roughly or adjust exposure and try again.")
        return star

    async def move(target):
        nonlocal moved
        update(state="Moving focuser")
        moved=moved or target!=origin
        await focuser.move(target,focus_run.stop)
        update(position=target)

    try:
        if command.action=="autofocus":
            sign=command.direction
            first=origin+sign*command.step*command.initial_steps
            if not 0<=first+sign*command.backlash<=focuser.maximum or not 0<=origin-sign*2*command.step<=focuser.maximum:
                raise ValueError("The autofocus sweep or backlash adjustment exceeds focuser travel")
            baseline=await capture(origin,strict=True)
            if command.backlash:
                await move(first+sign*command.backlash)
            position=first
            best=None
            for _ in range(command.initial_steps+15):
                if not 0<=position<=focuser.maximum:
                    break
                await move(position)
                measurement=await capture(position,strict=True)
                samples.append({"position":position,**measurement})
                update(samples=samples.copy())
                best=focus_minimum(samples)
                if best is not None:
                    break
                position-=sign*command.step
            if best is None:
                raise ValueError("The sweep did not bracket a reliable minimum. Adjust the step size or rough focus.")
            approach=best+sign*command.backlash
            if not 0<=approach<=focuser.maximum:
                raise ValueError("The best position leaves no room for backlash compensation")
            if command.backlash:
                await move(approach)
            await move(best)
            verified=await capture(best,strict=True)
            measured_best=min(point["hfd"] for point in samples)
            if verified["hfd"]>min(baseline["hfd"]*1.15,measured_best*1.25):
                raise ValueError("The verification image did not confirm best focus")
            update(best=best)
        elif command.action=="backlash":
            span = command.step*max(4,command.initial_steps)
            lower, upper = origin-span, origin+span
            margin = command.step*2
            if lower-margin<0 or upper+margin>focuser.maximum:
                raise ValueError("Insufficient focuser travel for the backlash sweep around the starting position")
            await capture(origin, strict=True)
            sweeps = []
            for direction in (1,-1):
                start, end = (lower,upper) if direction == 1 else (upper,lower)
                await move(start-direction*margin)
                sweep = []
                for position in range(start,end+direction,direction*command.step):
                    await move(position)
                    star = await capture(position,strict=True)
                    point = {"position":position,"direction":direction,**star}
                    sweep.append(point)
                    samples.append(point)
                    update(samples=samples.copy())
                sweeps.append(sweep)
            result = await asyncio.to_thread(measure_backlash,*sweeps,command.step)
            # Restore rough focus with the measured clearance in the final
            # autofocus approach direction.
            approach = origin+command.direction*result["recommended"]
            if not 0<=approach<=focuser.maximum:
                raise ValueError("Insufficient travel to restore focus with measured backlash")
            await move(approach)
            await move(origin)
            await capture(origin,strict=True)
            update(backlash_result=result)
        elif command.action=="loop":
            position=origin
            while not focus_run.stop.is_set():
                queued=focus_run.queued_position
                if queued is not None:
                    await move(queued)
                    position=queued
                    focus_run.queued_position=None
                await capture(position)
                await asyncio.sleep(.15)
        else:
            position=origin
            if command.action in ("move","goto"):
                position=command.position if command.action=="goto" else origin+command.direction*command.step
                await move(position)
            await capture(position)
        update(state="Idle" if command.action=="loop" else "Completed")
    except Exception as exc:
        diagnostic_trace.record("focus", "failure", error=type(exc).__name__)
        error="" if focus_run.stop.is_set() else str(exc)
        if moved and command.action in ("autofocus","backlash"):
            update(state="Restoring starting focus")
            try:
                await focuser.move(origin,asyncio.Event())
                update(position=origin)
            except Exception as restore:
                error=(error+" Could not restore starting focus: "+str(restore)).strip()
        update(state="Stopped" if focus_run.stop.is_set() else "Failed",error=error)
    finally:
        if interactive and acquisition.coordinator.mount_job=="focus":
            acquisition.coordinator.mount_job=None


@router.get("")
async def status():
    return run.state or {"state":"Idle"}


@router.get("/frame")
async def preview():
    if run.image is None:
        raise HTTPException(404,"Take a focus preview first")
    return Response(run.image,media_type="image/jpeg",headers={"Cache-Control":"no-store"})


@router.get("/star")
async def star_preview():
    if run.star_image is None:
        raise HTTPException(404,"No guide star in the focus preview")
    return Response(run.star_image,media_type="image/jpeg",headers={"Cache-Control":"no-store"})


@router.get("/devices")
async def devices(server:int,focuser:int):
    device=FocusDevice(acquisition.server_url(server),focuser,None)
    try:
        if not await device.read("connected"):
            raise ValueError("Connect your focuser in Device Management")
        return {"position":await device.read("position"),"maximum":await device.read("maxstep"),
                "temperature":await device.read("temperature",optional=True)}
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc


async def automatic_refocus(policy,camera,server,stop):
    focuser=FocusDevice(camera.url,policy.focuser,policy.limit)
    origin=await focuser.initialize()
    command=FocusCommand(server=server,camera=policy.camera,focuser=policy.focuser,action="autofocus",
                         exposure=policy.exposure,step=policy.step,initial_steps=policy.initial_steps,
                         backlash=policy.backlash,limit=policy.limit,direction=-1 if policy.reverse else 1)
    if not await camera.read("exposuremin")<=command.exposure<=await camera.read("exposuremax"):
        raise ValueError("Refocus exposure is outside the camera limits")
    width,height,maximum=await camera.read("numx"),await camera.read("numy"),await camera.read("maxadu")
    if not 0<width*height<=80_000_000:
        raise ValueError("Camera dimensions exceed autofocus limits")
    session=FocusRun(stop=stop)
    await execute(command,camera,focuser,origin,(width,height,maximum,None),session)
    acquisition.motion.ensure_not_cancelled(stop)
    if session.state.get("state")!="Completed":
        raise ValueError(session.state.get("error") or "Autofocus failed")
    return session.state["best"]


@router.post("/start",status_code=202)
async def start(command:FocusCommand):
    coordinator=acquisition.coordinator
    async with coordinator.controls:
        if coordinator.mount_job=="focus" and run.state.get("action")=="loop" and command.action in ("move","goto"):
            if run.stop.is_set() or run.queued_position is not None:
                raise HTTPException(409,"Wait for the previous focuser move")
            if (command.camera,command.focuser)!=(run.state["camera"],run.state["focuser"]):
                raise HTTPException(409,"Stop looping before changing focus devices")
            if command.focuser is None:
                raise HTTPException(409,"Connect an EAF for motorized focus")
            target = command.position if command.action=="goto" else run.state["position"]+command.direction*command.step
            if target is None or not 0<=target<=run.state["maximum"]:
                raise HTTPException(422,"Focus target exceeds the selected travel limit")
            run.queued_position=target
            return run.state
        if coordinator.active or coordinator.mount_job or coordinator.manual_hold or not await coordinator.accessories_idle():
            raise HTTPException(409,"Wait for active acquisition, focus or mount motion to finish")
        if guiding.guider.camera==command.camera:
            raise HTTPException(409,"The camera is reserved by guiding")
        url=acquisition.server_url(command.server)
        if (url,command.camera) in coordinator.video_cameras:
            raise HTTPException(409,"Stop video capture before focusing with this camera")
        camera=acquisition.Camera(url,command.camera)
        focus=FocusDevice(url,command.focuser,command.limit) if command.focuser is not None else None
        try:
            if command.action=="goto" and command.position is None:
                raise ValueError("Enter a focuser position")
            if focus is None and command.action not in ("preview","loop"):
                raise ValueError("Connect an EAF for motorized focus")
            origin=await focus.initialize() if focus else None
            if not await camera.read("connected") or await camera.read("camerastate")!=0:
                raise ValueError("Connect an idle imaging camera")
            if not await camera.read("exposuremin")<=command.exposure<=await camera.read("exposuremax"):
                raise ValueError("The exposure duration is outside the camera limits")
            width,height,maximum=await camera.read("numx"),await camera.read("numy"),await camera.read("maxadu")
            if not 0<width*height<=80_000_000:
                raise ValueError("Camera dimensions exceed focus limits")
            pattern=await camera.read("cfapattern",optional=True)
            if pattern and await camera.read("binx")==await camera.read("biny")==1:
                pattern=bayer_at_origin(await camera.read("bayeroffsetx"),await camera.read("bayeroffsety"),
                                        await camera.read("startx"),await camera.read("starty"),pattern)
            else:
                pattern=None
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from exc
        coordinator.mount_job="focus"
        run.stop=asyncio.Event()
        run.image=None
        run.star_image=None
        run.queued_position=None
        run.state={"state":"Preparing","position":origin,"samples":[],"camera":command.camera,"focuser":command.focuser,
                   "maximum":focus.maximum if focus else None,"action":command.action}
        run.task=asyncio.create_task(execute(command,camera,focus,origin,(width,height,maximum,pattern)))
    return run.state


@router.post("/apply-backlash/{profile_id}")
def apply_backlash(profile_id: int):
    from .database import connection

    result = run.state.get("backlash_result")
    if run.state.get("state") != "Completed" or run.state.get("action") != "backlash" or not result:
        raise HTTPException(409, "Complete a backlash measurement first")
    with connection() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (profile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Profile not found")
        config = json.loads(row[0])
        slots = config.get("slots", {})
        if slots.get("eaf") != run.state.get("focuser") or run.state.get("camera") not in (
                slots.get("main"),slots.get("second"),slots.get("third")):
            raise HTTPException(409, "The measured focuser and camera do not match this profile")
        preferences = config.setdefault("preferences", {})
        settings = json.loads(preferences.get("astroapp.focus.settings", "{}"))
        settings["backlash"] = result["recommended"]
        preferences["astroapp.focus.settings"] = json.dumps(settings)
        db.execute("UPDATE rig_profiles SET configuration=? WHERE id=?", (json.dumps(config), profile_id))
    return {"settings":settings,"backlash":result["recommended"]}


@router.post("/stop")
async def stop():
    run.stop.set()
    return {"state":"Stopping"}


async def shutdown():
    if run.task and not run.task.done():
        run.stop.set()
        await run.task
