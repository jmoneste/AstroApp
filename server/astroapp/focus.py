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
from .images import jpeg_preview, bayer_at_origin, debayer, preview_white_balance_enabled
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


def focus_stars(data, maximum, bayer=None):
    linear = debayer(data, bayer) if bayer and data.ndim == 2 else data
    if linear.ndim == 3:
        linear = linear.mean(axis=-1)
    stars = guide_stars(linear, maximum, snr_min=5, hfd_min=.8, hfd_max=44, aperture=24, limit=45)
    if linear is data:
        return stars
    # Interpolation can hide clipping in a single Bayer channel.
    return [star for star in stars if data[round(star["y"])-2:round(star["y"])+3,
                                          round(star["x"])-2:round(star["x"])+3].max() < maximum*.98]


def find_focus_star(pixels, maximum, bayer, previous):
    height, width = pixels.shape[:2]
    if previous:
        centers = [previous]
        radius = 192
    else:
        radius = 640
        centers = [(width/2, height/2)]
        # Overlapping windows cover the rest of the sensor if the center
        # has no suitable star. Keep photometry at native pixel scale.
        centers.extend(sorted(((min(x,width-1),min(y,height-1))
                               for y in range(radius,height+radius,1100) for x in range(radius,width+radius,1100)),
                              key=lambda p: math.hypot(p[0]-width/2,p[1]-height/2)))
    for cx, cy in centers:
        left, top = max(0,int(cx)-radius), max(0,int(cy)-radius)
        crop = pixels[top:min(height,int(cy)+radius),left:min(width,int(cx)+radius)]
        if min(crop.shape[:2]) < 56:
            continue
        pattern = bayer_at_origin(0,0,left,top,bayer) if bayer else None
        stars = focus_stars(crop,maximum,pattern)
        for star in stars:
            star["x"] += left
            star["y"] += top
        if previous:
            nearby = [star for star in stars if math.hypot(star["x"]-cx,star["y"]-cy)<=72]
            return min(nearby,key=lambda star: math.hypot(star["x"]-cx,star["y"]-cy),default=None)
        if stars:
            return max(stars,key=lambda star: star["snr"]*star["roundness"])
    return None


async def focus_bayer(camera):
    pattern = await camera.read("cfapattern",optional=True)
    if pattern not in {"RGGB","BGGR","GRBG","GBRG"} or await camera.read("binx") != 1 or await camera.read("biny") != 1:
        return None
    return bayer_at_origin(await camera.read("bayeroffsetx",optional=True) or 0,
                          await camera.read("bayeroffsety",optional=True) or 0,
                          await camera.read("startx",optional=True) or 0,
                          await camera.read("starty",optional=True) or 0,pattern)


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
        self.minimum=int(await self.read("minstep",optional=True) or 0)
        self.increment=int(await self.read("maxincrement"))
        if self.user_limit is not None:
            self.maximum=min(self.maximum,self.user_limit)
        if self.increment<1:
            raise ValueError("Focuser does not report a valid move increment")
        return int(await self.read("position"))

    async def move(self,target,stop):
        if not self.minimum<=target<=self.maximum:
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
            await asyncio.sleep(.3)
            acquisition.motion.ensure_not_cancelled(stop)
            if await self.read("ismoving") or int(await self.read("position"))!=next_position:
                raise ValueError("The focuser position changed after the driver reported it had settled")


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

    async def capture(position):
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
        star = await asyncio.to_thread(find_focus_star,pixels,maximum,bayer,star_position)
        if star:
            star_position=(star["x"],star["y"])
        focus_run.star_image=None
        if star and interactive:
            x,y=round(star["x"]),round(star["y"])
            left, top = max(0,x-22), max(0,y-22)
            stamp=pixels[top:y+23,left:x+23]
            pattern=bayer_at_origin(0,0,left,top,bayer) if bayer else None
            focus_run.star_image=await asyncio.to_thread(jpeg_preview,stamp,max_width=64,max_height=64,max_adu=maximum,bayer=pattern)
        if interactive:
            focus_run.image=await asyncio.to_thread(jpeg_preview,pixels,max_width=1400,max_height=1000,bayer=bayer,max_adu=maximum,
                                                       white_balance=bool(bayer or pixels.ndim==3) and preview_white_balance_enabled(command.camera))
        update(star=star,frame=time.time(),width=width,height=height)
        return star

    async def sample(position):
        for attempt in range(2):
            star = await capture(position)
            if star:
                return star
            if not attempt:
                update(state="Retrying star measurement")
        if star_position:
            raise ValueError(f"Lost the focus star at position {position} after two exposures. Check tracking or reduce the focus step.")
        raise ValueError("No usable unsaturated star was found across the frame. Check rough focus and exposure.")

    async def move(target):
        nonlocal moved
        update(state="Moving focuser")
        moved=moved or target!=origin
        await focuser.move(target,focus_run.stop)
        update(position=target)

    try:
        if command.action=="autofocus":
            sign=command.direction
            minimum = getattr(focuser,"minimum",0)
            first=origin+sign*command.step*command.initial_steps
            if not minimum<=first+sign*command.backlash<=focuser.maximum or not minimum<=origin-sign*2*command.step<=focuser.maximum:
                sign = -sign
                first=origin+sign*command.step*command.initial_steps
            if not minimum<=first+sign*command.backlash<=focuser.maximum or not minimum<=origin-sign*2*command.step<=focuser.maximum:
                raise ValueError("The autofocus sweep or backlash adjustment exceeds focuser travel")
            baseline=await sample(origin)
            best=None
            for sweep in range(2):
                if command.backlash:
                    await move(first+sign*command.backlash)
                position=first
                retry=False
                samples.clear()
                for _ in range(command.initial_steps+15):
                    if not minimum<=position<=focuser.maximum:
                        break
                    await move(position)
                    measurement=await sample(position)
                    samples.append({"position":position,**measurement})
                    update(samples=samples.copy())
                    best=focus_minimum(samples)
                    if best is not None:
                        break
                    if not sweep and len(samples)==3 and samples[0]["hfd"]<samples[1]["hfd"]<samples[2]["hfd"] and samples[2]["hfd"]>samples[0]["hfd"]*1.08:
                        extended=first+sign*command.step*max(3,command.initial_steps)
                        if minimum<=extended+sign*command.backlash<=focuser.maximum:
                            update(state="Extending focus sweep",position=position)
                            first=extended
                            retry=True
                            break
                    position-=sign*command.step
                if not retry:
                    break
            if best is None:
                raise ValueError("The sweep did not bracket a reliable minimum. Adjust the step size or rough focus.")
            measured_point=min(samples,key=lambda point:point["hfd"])
            threshold=min(baseline["hfd"]*1.15,measured_point["hfd"]*1.25)
            for candidate in dict.fromkeys((best,measured_point["position"])):
                # Return via the sampled flank even when no backlash has been
                # entered. The verification must use the same approach as the sweep.
                approach=first+sign*command.backlash
                await move(approach)
                await move(candidate)
                verified=await sample(candidate)
                update(verification={"position":candidate,"hfd":verified["hfd"],"limit":threshold})
                if verified["hfd"]<=threshold:
                    update(best=candidate)
                    break
            else:
                raise ValueError(f"Focus verification measured {verified['hfd']:.2f} px HFD at {candidate}; expected at most {threshold:.2f} px. Check focuser backlash or slippage.")
        elif command.action=="backlash":
            span = command.step*max(4,command.initial_steps)
            margin = max(command.step*2, command.backlash)
            midpoint = origin
            await sample(origin)
            for attempt in range(2):
                lower, upper = midpoint-span, midpoint+span
                if lower-margin<getattr(focuser,"minimum",0) or upper+margin>focuser.maximum:
                    raise ValueError("Insufficient focuser travel for both backlash sweeps and take-up moves")
                sweeps = []
                samples.clear()
                for direction in (1,-1):
                    start, end = (lower,upper) if direction == 1 else (upper,lower)
                    await move(start-direction*margin)
                    sweep = []
                    for position in range(start,end+direction,direction*command.step):
                        await move(position)
                        star = await sample(position)
                        point = {"position":position,"direction":direction,**star}
                        sweep.append(point)
                        samples.append(point)
                        update(samples=samples.copy())
                    sweeps.append(sweep)
                minima = [min(sweep,key=lambda row:row["hfd"])["position"] for sweep in sweeps]
                if not attempt and (max(minima)<=lower+command.step or min(minima)>=upper-command.step):
                    midpoint = round(sum(minima)/2)
                    continue
                result = await asyncio.to_thread(measure_backlash,*sweeps,command.step)
                break
            # Restore rough focus with the measured clearance in the final
            # autofocus approach direction.
            approach = origin+command.direction*result["recommended"]
            if not getattr(focuser,"minimum",0)<=approach<=focuser.maximum:
                raise ValueError("Insufficient travel to restore focus with measured backlash")
            await move(approach)
            await move(origin)
            await sample(origin)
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
    await execute(command,camera,focuser,origin,(width,height,maximum,await focus_bayer(camera)),session)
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
            pattern=await focus_bayer(camera)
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


class FilterFocusCommand(BaseModel):
    profile_id: int = Field(ge=1)
    server: int = Field(ge=1)
    exposure: float = Field(default=2, ge=.05, le=30)
    step: int = Field(default=50, ge=1, le=10000)
    initial_steps: int = Field(default=4, ge=1, le=8)
    backlash: int = Field(default=0, ge=0, le=10000)
    limit: int | None = Field(default=None, ge=1)
    reverse: bool = False


async def measure_filter_positions(command, camera, wheel, focuser, slots, original_slot, origin):
    from . import filter_settings
    from .refocus import RefocusPolicy
    stop = run.stop
    device = FocusDevice(camera.url, focuser, command.limit)
    try:
        await device.initialize()
        for index, slot in enumerate(slots):
            if slot["name"].strip().upper() == "NONE":
                continue
            acquisition.motion.ensure_not_cancelled(stop)
            run.state.update(state="Focusing", current_filter=slot["name"])
            await acquisition.prepare_filter(camera.url, wheel, index, stop)
            if slot["position"] is not None:
                await device.move(slot["position"], stop)
            policy = RefocusPolicy(focuser=focuser,camera=run.state["camera"],exposure=command.exposure,
                                   step=command.step,initial_steps=command.initial_steps,backlash=command.backlash,
                                   limit=command.limit,reverse=command.reverse)
            best = await automatic_refocus(policy,camera,command.server,stop)
            slot["position"] = best
            filter_settings.save(wheel, slots, profile_id=command.profile_id)
            run.state["results"] = [dict(item) for item in slots]
        await acquisition.prepare_filter(camera.url, wheel, original_slot, stop)
        await device.move(slots[original_slot]["position"] if slots[original_slot]["position"] is not None else origin, stop)
        run.state.update(state="Completed",current_filter=None)
    except Exception as exc:
        run.state.update(state="Stopped" if stop.is_set() else "Failed", error=str(exc))
        try:
            await acquisition.prepare_filter(camera.url,wheel,original_slot,asyncio.Event())
            await device.move(origin, asyncio.Event())
        except Exception as restore:
            run.state["error"] += f" · Could not restore original filter and focus: {restore}"
    finally:
        acquisition.coordinator.mount_job = None


@router.post("/filter-positions",status_code=202)
async def start_filter_positions(command: FilterFocusCommand):
    from .database import connection
    from . import filter_settings
    coordinator = acquisition.coordinator
    async with coordinator.controls:
        if coordinator.active or coordinator.mount_job or coordinator.video_cameras or not await coordinator.accessories_idle():
            raise HTTPException(409, "Stop active acquisition, video or accessory motion first")
        with connection() as db:
            row = db.execute("SELECT configuration FROM rig_profiles WHERE id=?", (command.profile_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Choose a saved profile")
        assigned = json.loads(row[0]).get("slots", {})
        if not all(assigned.get(role) for role in ("main","efw","eaf")):
            raise HTTPException(409, "Assign a main camera, EFW and EAF in the profile")
        camera = acquisition.Camera(acquisition.server_url(command.server), assigned["main"])
        if guiding.guider.camera == assigned["main"]:
            raise HTTPException(409, "The main camera is reserved by guiding")
        try:
            if not await camera.read("connected") or await camera.read("camerastate") != 0:
                raise ValueError("Connect an idle imaging camera")
            original_slot, _, _ = await acquisition.prepare_filter(camera.url, assigned["efw"], None, asyncio.Event())
            names = await local_indi.get(camera.url, f"/devices/filterwheel/{assigned['efw']}/names")
            slots = filter_settings.read(assigned["efw"], names)
            if any(slot["filter_id"] is None and slot["name"].upper() != "NONE" for slot in slots):
                raise ValueError("Assign every filter or NONE in the EFW filter settings first")
            if all(slot["name"].upper() == "NONE" for slot in slots):
                raise ValueError("Assign at least one installed filter")
            origin = await FocusDevice(camera.url, assigned["eaf"], command.limit).initialize()
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        coordinator.mount_job = "focus"
        run.stop = asyncio.Event()
        run.state = {"state":"Preparing", "action":"filter-positions", "camera":assigned["main"],
                     "focuser":assigned["eaf"], "filterwheel":assigned["efw"], "results":slots, "current_filter":None}
        run.task = asyncio.create_task(measure_filter_positions(command,camera,assigned["efw"],assigned["eaf"],slots,original_slot,origin))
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
