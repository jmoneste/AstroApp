"""Single-frame polar refinement using the camera's solved orientation."""
from datetime import datetime, timedelta, timezone

import astropy.units as u
import numpy as np
from astropy.coordinates import AltAz, EarthLocation, SkyCoord
from astropy.time import Time
from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from .acquisition import quick_frame, router, solve_quick_preview
from .mount_workflows import Pointing


class SolvedPose(BaseModel):
    ra: float = Field(ge=0, lt=360)
    dec: float = Field(ge=-90, le=90)
    angle: float = Field(ge=0, le=360)
    parity: str
    observed_at: AwareDatetime


class PolarReference(BaseModel):
    latitude: float = Field(gt=-89.5, lt=89.5)
    longitude: float = Field(ge=-180, le=180)
    elevation: float = Field(ge=-500, le=10000)
    axis_altitude_deg: float = Field(ge=-90, le=90)
    axis_azimuth_deg: float = Field(ge=0, le=360)
    reference: SolvedPose
    camera: int = Field(ge=0)
    server_id: int = Field(ge=1)


def solved_pose(solution, stamp):
    return {"ra":solution["ra_icrs_deg"],"dec":solution["dec_icrs_deg"],
            "angle":solution["positive_y_angle_at_center_deg_east_of_north"],
            "parity":solution["parity"],"observed_at":stamp.isoformat()}


def horizontal_basis(pose,location):
    center=SkyCoord(pose.ra*u.deg,pose.dec*u.deg,frame="icrs")
    along_y=center.directional_offset_by(pose.angle*u.deg,.05*u.deg)
    horizontal=AltAz(obstime=Time(pose.observed_at),location=location)
    unit=center.transform_to(horizontal).cartesian.xyz.value
    edge=along_y.transform_to(horizontal).cartesian.xyz.value
    y=edge-(edge@unit)*unit
    y/=np.linalg.norm(y)
    return np.column_stack((unit,y,np.cross(unit,y)))


def axis_direction(altitude, azimuth):
    alt,az=np.radians([altitude,azimuth])
    return np.array([np.cos(alt)*np.cos(az),np.cos(alt)*np.sin(az),np.sin(alt)])


def refinement(data, latest):
    if latest.parity!=data.reference.parity:
        raise ValueError("Image parity changed. Restore the baseline camera orientation or take three new points.")
    loc=EarthLocation.from_geodetic(data.longitude*u.deg,data.latitude*u.deg,data.elevation*u.m)
    before=horizontal_basis(data.reference,loc)
    after=horizontal_basis(latest,loc)
    # Relative camera attitude includes sidereal RA rotation, which leaves the
    # polar axis invariant, and the rigid motion from the mechanical knobs.
    axis=after@before.T@axis_direction(data.axis_altitude_deg,data.axis_azimuth_deg)
    alt=np.degrees(np.arctan2(axis[2],np.hypot(*axis[:2])))
    az=np.degrees(np.arctan2(axis[1],axis[0]))%360
    pole_alt=abs(data.latitude)
    pole_az=0 if data.latitude>0 else 180
    pole=axis_direction(pole_alt,pole_az)
    difference=np.degrees(np.arctan2(np.linalg.norm(np.cross(axis,pole)),axis@pole))
    return {"axis_altitude_deg":float(alt),"axis_azimuth_deg":float(az),
            "increase_altitude_deg":float(pole_alt-alt),
            "clockwise_azimuth_adjustment_deg":float((pole_az-az+180)%360-180),
            "total_error_arcmin":float(60*difference)}


@router.post("/acquisition/preview/{job}/polar-correction")
async def correction(job: str, baseline: PolarReference):
    import asyncio
    frame=quick_frame(job)[0]
    if (frame["server_id"],frame["camera"])!=(baseline.server_id,baseline.camera):
        raise HTTPException(422,"Use the camera that took the reference image")
    reference=baseline.reference
    center=Pointing(ra=reference.ra,dec=reference.dec)
    solution=await solve_quick_preview(job,center)
    header=frame["metadata"]
    stamp=datetime.fromisoformat(header["DATE-OBS"]).replace(tzinfo=timezone.utc)
    stamp+=timedelta(seconds=header["EXPTIME"]/2)
    try:
        return await asyncio.to_thread(refinement,baseline,SolvedPose(**solved_pose(solution,stamp)))
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
