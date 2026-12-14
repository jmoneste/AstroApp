"""Read north-up HiPS tiles from a user-managed N.I.N.A. cache."""
import io
import math
import os
from functools import lru_cache
from pathlib import Path, PureWindowsPath
import xml.etree.ElementTree as ET

import numpy as np
from astropy.wcs import WCS
from PIL import Image
from scipy.ndimage import map_coordinates

from .database import connection


def directory():
    with connection() as db:
        row=db.execute("SELECT value FROM app_metadata WHERE key='nina_cache'").fetchone()
    return Path(row[0]) if row and row[0] else None if row else Path(os.getenv("ASTROAPP_NINA_CACHE","/srv/astroapp/nina-cache"))


@lru_cache(maxsize=4)
def index(path,modified):
    if path.stat().st_size > 16*1024**2:
        raise ValueError("CacheInfo.xml exceeds the index size limit")
    raw=path.read_bytes()
    if b"<!DOCTYPE" in raw.upper():
        raise ValueError("CacheInfo.xml must not contain a document type declaration")
    root=ET.fromstring(raw)
    if root.tag!="ImageCacheInfo":
        raise ValueError("Expected a N.I.N.A. ImageCacheInfo index")
    tiles=[]
    for item in root.iter("Image"):
        try:
            name=item.attrib["FileName"]
            ra,dec,width,height,rotation=(float(item.attrib[k]) for k in ("RA","Dec","FoVW","FoVH","Rotation"))
            if (Path(name).name!=name or PureWindowsPath(name).name!=name or not name.lower().endswith((".jpg",".jpeg",".png"))
                or item.get("Source")!="Hips2FitsSurvey" or rotation!=0
                or not all(map(math.isfinite,(ra,dec,width,height))) or not -90<=dec<=90
                or not 0<width<=7200 or not 0<height<=7200):
                continue
            tiles.append(((ra*15)%360,dec,width/60,height/60,name))
        except (KeyError,ValueError):
            continue
    return tuple(tiles)


def tiles_at(folder):
    path=folder/"CacheInfo.xml"
    return index(path,path.stat().st_mtime_ns)


def tan_wcs(ra,dec,width,height,nx,ny):
    wcs=WCS(naxis=2)
    wcs.wcs.crval=[ra,dec]
    wcs.wcs.crpix=[(nx+1)/2,(ny+1)/2]
    wcs.wcs.ctype=["RA---TAN","DEC--TAN"]
    wcs.wcs.cdelt=[-2*math.degrees(math.tan(math.radians(width)/2))/nx,
                  -2*math.degrees(math.tan(math.radians(height)/2))/ny]
    return wcs


def render(ra,dec,fov,size=768):
    folder=directory()
    if folder is None:
        return None
    try:
        tiles=tiles_at(folder)
    except (OSError,ValueError,ET.ParseError):
        return None
    if not tiles:
        return None
    positions=np.array([tile[:4] for tile in tiles])
    a,d=np.radians(positions[:,:2]).T
    rra,rdec=np.radians((ra,dec))
    distances=np.degrees(np.arccos(np.clip(np.sin(rdec)*np.sin(d)+np.cos(rdec)*np.cos(d)*np.cos(a-rra),-1,1)))
    nearby=np.flatnonzero(distances<=.85*(fov+np.max(positions[:,2:4],axis=1)))
    closest=nearby[np.argsort(distances[nearby])][:64]
    if not len(closest):
        return None
    yy,xx=np.indices((size,size))
    world=tan_wcs(ra,dec,fov,fov,size,size).pixel_to_world_values(xx,yy)
    rgb=np.zeros((size,size,3),dtype=np.uint8)
    filled=np.zeros((size,size),dtype=bool)
    resolved=folder.resolve()
    for i in closest:
        a,d,w,h,name=tiles[i]
        file=(folder/name).resolve()
        if not file.is_relative_to(resolved):
            continue
        try:
            with Image.open(file) as image:
                if size<=192:
                    image.draft("RGB",(480,480))
                image.thumbnail((2400,2400))
                raw=np.asarray(image.convert("RGB"))
        except (OSError,ValueError,Image.DecompressionBombError):
            continue
        ny,nx=raw.shape[:2]
        x,y=tan_wcs(a,d,w,h,nx,ny).world_to_pixel_values(*world)
        use=(~filled)&(x>=0)&(x<=nx-1)&(y>=0)&(y<=ny-1)
        for channel in range(3):
            rgb[:,:,channel][use]=map_coordinates(raw[:,:,channel],[y[use],x[use]],order=1)
        filled|=use
        if filled.all():
            break
    if filled.mean() < .8:
        return None
    result=io.BytesIO()
    Image.fromarray(rgb).save(result,format="JPEG",quality=86)
    return result.getvalue()
