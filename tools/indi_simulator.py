"""Simulated observatory for demonstrations, screenshots and tests without hardware.

Speaks the INDI protocol on 127.0.0.1:7624 with two imaging cameras, a guide
camera, mount, focuser, filter wheel, rotator, power box and cloud sensor.
Stars come from a repeatable procedural sky, so GoTo, focus, guiding and video
respond to commands. `tools/solve-field` answers plate solves for these frames.

    python tools/indi_simulator.py

Never run it on the observatory server while the real INDI service is active."""
import argparse
import asyncio
import base64
import io
import json
import math
import tempfile
import time
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import quoteattr

import numpy as np
from astropy.io import fits
from astropy.utils import iers

# Stay offline. The bundled Earth-orientation data is accurate enough here.
iers.conf.auto_download = False
iers.conf.auto_max_age = None
POINTING = Path(tempfile.gettempdir())/"astroapp-simulator-pointing.json"
MAIN, PLANET, GUIDE = "ZWO CCD ASI2600MC Pro", "ZWO CCD ASI662MC", "ZWO CCD ASI120MM Mini"
MOUNT, FOCUSER, WHEEL, ROTATOR = "Mount Simulator", "Focuser Simulator", "Filter Wheel Simulator", "Rotator Simulator"
POWER, WEATHER = "TerransPowerBoxGoV2", "Cloud Sensor Simulator"
BEST_FOCUS = 24850
SIDEREAL = 15.0410671


class Vector:
    def __init__(self, kind, name, members, *, perm="rw", state="Idle", group="Main", rule="OneOfMany", hidden=False):
        # members: name -> (label, value, min, max, step)
        self.kind, self.name, self.perm, self.state, self.group, self.rule = kind, name, perm, state, group, rule
        self.members = {key: list(value) for key, value in members.items()}
        self.hidden = hidden

    def __getitem__(self, key):
        return self.members[key][1]

    def __setitem__(self, key, value):
        self.members[key][1] = value

    def define(self, device):
        body = ""
        for key, (label, value, *limits) in self.members.items():
            extra = ""
            if self.kind == "Number":
                low, high, step = limits
                extra = f' format="%g" min="{low}" max="{high}" step="{step}"'
            text = "" if self.kind == "BLOB" else str(value)
            body += f"<def{self.kind} name={quoteattr(key)} label={quoteattr(label)}{extra}>{text}</def{self.kind}>"
        rule = f' rule="{self.rule}"' if self.kind == "Switch" else ""
        perm = "" if self.kind == "Light" else f' perm="{self.perm}"'
        return (f'<def{self.kind}Vector device={quoteattr(device)} name={quoteattr(self.name)} label={quoteattr(self.name)} '
                f'group="{self.group}" state="{self.state}"{perm}{rule} timeout="60">{body}</def{self.kind}Vector>')

    def update(self, device):
        body = "".join(f"<one{self.kind} name={quoteattr(key)}>{value[1]}</one{self.kind}>" for key, value in self.members.items())
        timeout = "" if self.kind == "Light" else ' timeout="60"'
        return (f'<set{self.kind}Vector device={quoteattr(device)} name={quoteattr(self.name)} state="{self.state}"{timeout}>'
                f"{body}</set{self.kind}Vector>")


def switch(name, choices, on, **options):
    return Vector("Switch", name, {key: (label, "On" if key == on else "Off") for key, label in choices.items()}, **options)


def numbers(name, members, **options):
    return Vector("Number", name, members, **options)


class Device:
    interface = 0

    def __init__(self, hub, name):
        self.hub, self.name, self.vectors = hub, name, {}
        self.add(switch("CONNECTION", {"CONNECT": "Connect", "DISCONNECT": "Disconnect"}, "DISCONNECT"))
        self.add(Vector("Text", "DRIVER_INFO", {
            "DRIVER_NAME": ("Name", name), "DRIVER_EXEC": ("Exec", "indi_simulator"),
            "DRIVER_VERSION": ("Version", "1.0"), "DRIVER_INTERFACE": ("Interface", str(self.interface))}, perm="ro"))

    def add(self, vector):
        self.vectors[vector.name] = vector
        return vector

    def __getitem__(self, name):
        return self.vectors[name]

    @property
    def connected(self):
        return self["CONNECTION"]["CONNECT"] == "On"

    def push(self, name, state=None):
        vector = self[name]
        if state:
            vector.state = state
        self.hub.broadcast(vector.update(self.name))

    async def receive(self, name, values):
        vector = self.vectors.get(name)
        if vector is None:
            return
        if vector.kind == "Switch" and vector.rule == "OneOfMany" and "On" in values.values():
            for key in vector.members:
                vector[key] = "On" if values.get(key) == "On" else "Off"
        else:
            for key, value in values.items():
                if key in vector.members:
                    vector[key] = float(value) if vector.kind == "Number" else value
        await self.changed(name, values)

    async def changed(self, name, values):
        self.push(name, "Ok")

    async def tick(self):
        pass


# Sky ---------------------------------------------------------------------
def sky_stars(ra, dec, radius):
    """Repeatable stars around a position as (ra, dec, brightness, color)."""
    size = .5
    found = []
    for row in range(math.floor((dec-radius)/size), math.floor((dec+radius)/size)+1):
        cells = max(1, round(360*max(.02, math.cos(math.radians((row+.5)*size)))/size))
        span = math.ceil(radius/size)+1
        middle = math.floor((ra % 360)/360*cells)
        for column in range(middle-span, middle+span+1):
            seed = np.random.default_rng((row+1000)*100003+column % cells)
            count = 60
            stars = np.empty((count, 4))
            stars[:, 0] = (column % cells+seed.random(count))/cells*360
            stars[:, 1] = (row+seed.random(count))*size
            stars[:, 2] = 420*seed.pareto(1.15, count)+160
            stars[:, 3] = seed.random(count)
            found.append(stars)
    return np.concatenate(found)


def project(ra, dec, ra0, dec0):
    """Tangent-plane offsets in arcseconds, east and north."""
    ra, dec, ra0, dec0 = (np.radians(value) for value in (ra, dec, ra0, dec0))
    cosine = np.sin(dec0)*np.sin(dec)+np.cos(dec0)*np.cos(dec)*np.cos(ra-ra0)
    east = np.cos(dec)*np.sin(ra-ra0)/cosine
    north = (np.cos(dec0)*np.sin(dec)-np.sin(dec0)*np.cos(dec)*np.cos(ra-ra0))/cosine
    east, north = np.degrees(east)*3600, np.degrees(north)*3600
    return np.where(cosine > .5, east, 1e9), np.where(cosine > .5, north, 1e9)


def stamp_stars(image, x, y, flux, fwhm, color=None):
    height, width = image.shape[:2]
    sigma = fwhm/2.355
    half = int(min(40, max(4, math.ceil(4*sigma))))
    for index in np.flatnonzero((x > -half) & (x < width+half) & (y > -half) & (y < height+half)):
        cx, cy = x[index], y[index]
        left, right = max(0, int(cx)-half), min(width, int(cx)+half+1)
        top, bottom = max(0, int(cy)-half), min(height, int(cy)+half+1)
        if left >= right or top >= bottom:
            continue
        column = np.exp(-((np.arange(left, right)-cx)**2)/(2*sigma**2))
        line = np.exp(-((np.arange(top, bottom)-cy)**2)/(2*sigma**2))
        patch = np.outer(line, column)*flux[index]/max(1., sigma**2)
        if color is None:
            image[top:bottom, left:right] += patch
        else:
            image[top:bottom, left:right] += patch[..., None]*color[index]


def nebula(shape, rng):
    """Soft colored clouds, denser at the center."""
    height, width = shape
    cloud = np.zeros(shape, np.float32)
    yy, xx = np.mgrid[:height, :width].astype(np.float32)
    for octave, weight in ((3, 1.), (6, .6), (12, .35), (24, .2), (48, .1)):
        grid = rng.random((octave+2, octave+2)).astype(np.float32)
        gy, gx = yy/height*octave, xx/width*octave
        iy, ix = gy.astype(int), gx.astype(int)
        fy, fx = gy-iy, gx-ix
        fy, fx = fy*fy*(3-2*fy), fx*fx*(3-2*fx)
        cloud += weight*((grid[iy, ix]*(1-fx)+grid[iy, ix+1]*fx)*(1-fy)+(grid[iy+1, ix]*(1-fx)+grid[iy+1, ix+1]*fx)*fy)
    cloud = np.clip((cloud-.95)/.9, 0, 1)**1.6
    glow = np.exp(-(((xx-width*.52)/(width*.3))**2+((yy-height*.5)/(height*.33))**2))
    return cloud*glow


class Camera(Device):
    interface = 2

    def __init__(self, hub, name, width, height, pitch, focal, *, color, cooled=False, video=False, angle=0.):
        super().__init__(hub, name)
        self.width, self.height, self.pitch, self.focal, self.color, self.angle = width, height, pitch, focal, color, angle
        self.exposing = None
        self.streaming = None
        self.temperature, self.target = 18.4, None
        self.cooled = cooled
        self.rng = np.random.default_rng(zlib.crc32(name.encode()))
        self.add(numbers("CCD_EXPOSURE", {"CCD_EXPOSURE_VALUE": ("Duration", 0, .001, 3600, 0)}, state="Ok"))
        self.add(switch("CCD_ABORT_EXPOSURE", {"ABORT": "Abort"}, None, rule="AtMostOne"))
        self.add(numbers("CCD_FRAME", {"X": ("Left", 0, 0, width-1, 1), "Y": ("Top", 0, 0, height-1, 1),
                                       "WIDTH": ("Width", width, 1, width, 1), "HEIGHT": ("Height", height, 1, height, 1)}))
        self.add(numbers("CCD_BINNING", {"HOR_BIN": ("X", 1, 1, 4, 1), "VER_BIN": ("Y", 1, 1, 4, 1)}))
        self.add(numbers("CCD_INFO", {
            "CCD_MAX_X": ("Width", width, 1, 16000, 0), "CCD_MAX_Y": ("Height", height, 1, 16000, 0),
            "CCD_PIXEL_SIZE": ("Pixel", pitch, 1, 40, 0), "CCD_PIXEL_SIZE_X": ("Pixel X", pitch, 1, 40, 0),
            "CCD_PIXEL_SIZE_Y": ("Pixel Y", pitch, 1, 40, 0), "CCD_BITSPERPIXEL": ("Bits", 16, 8, 64, 0)}, perm="ro"))
        self.add(numbers("CCD_CONTROLS", {"Gain": ("Gain", 100, 0, 500, 1), "Offset": ("Offset", 50, 0, 240, 1)}))
        self.add(switch("CCD_FRAME_TYPE", {f"FRAME_{kind}": kind.title() for kind in ("LIGHT", "BIAS", "DARK", "FLAT")}, "FRAME_LIGHT"))
        self.add(switch("UPLOAD_MODE", {"UPLOAD_CLIENT": "Client", "UPLOAD_LOCAL": "Local", "UPLOAD_BOTH": "Both"}, "UPLOAD_CLIENT"))
        self.add(switch("CCD_COMPRESSION", {"INDI_ENABLED": "On", "INDI_DISABLED": "Off"}, "INDI_DISABLED"))
        self.add(Vector("BLOB", "CCD1", {"CCD1": ("Image", "")}, perm="ro"))
        if color:
            self.add(Vector("Text", "CCD_CFA", {"CFA_OFFSET_X": ("X", "0"), "CFA_OFFSET_Y": ("Y", "0"), "CFA_TYPE": ("Filter", "RGGB")}))
        self.add(numbers("CCD_TEMPERATURE", {"CCD_TEMPERATURE_VALUE": ("Temperature", self.temperature, -50, 50, 0)},
                         perm="rw" if cooled else "ro", state="Ok"))
        if cooled:
            self.add(switch("CCD_COOLER", {"COOLER_ON": "On", "COOLER_OFF": "Off"}, "COOLER_OFF"))
            self.add(numbers("CCD_COOLER_POWER", {"CCD_COOLER_VALUE": ("Power", 0, 0, 100, 1)}, perm="ro"))
        if video:
            self.add(switch("CCD_VIDEO_STREAM", {"STREAM_ON": "On", "STREAM_OFF": "Off"}, "STREAM_OFF"))
            self.add(numbers("STREAMING_EXPOSURE", {"STREAMING_EXPOSURE_VALUE": ("Exposure", .02, .0001, 60, .001),
                                                    "STREAMING_DIVISOR_VALUE": ("Divisor", 1, 1, 15, 1)}))
            self.add(switch("STREAM_FULL_DEPTH", {"FULL_DEPTH_8BIT": "8", "FULL_DEPTH_16BIT": "16"}, "FULL_DEPTH_8BIT"))
            self.add(numbers("FPS", {"EST_FPS": ("Instant", 0, 0, 999, 0), "AVG_FPS": ("Average", 0, 0, 999, 0)}, perm="ro"))

    async def changed(self, name, values):
        if name == "CONNECTION":
            self.push(name, "Ok")
            self.push("CCD_TEMPERATURE", "Ok")
        elif name == "CCD_EXPOSURE":
            self.push(name, "Busy")
            self.exposing = asyncio.create_task(self.expose(self["CCD_EXPOSURE"]["CCD_EXPOSURE_VALUE"]))
        elif name == "CCD_ABORT_EXPOSURE":
            if self.exposing:
                self.exposing.cancel()
            self["CCD_EXPOSURE"]["CCD_EXPOSURE_VALUE"] = 0
            self.push("CCD_EXPOSURE", "Idle")
            self[name]["ABORT"] = "Off"
            self.push(name, "Ok")
        elif name == "CCD_TEMPERATURE":
            self.target = float(values["CCD_TEMPERATURE_VALUE"])
            self[name]["CCD_TEMPERATURE_VALUE"] = round(self.temperature, 1)
            self["CCD_COOLER"]["COOLER_ON"], self["CCD_COOLER"]["COOLER_OFF"] = "On", "Off"
            self.push("CCD_COOLER", "Ok")
            self.push(name, "Busy")
        elif name == "CCD_VIDEO_STREAM":
            if self.streaming:
                self.streaming.cancel()
                self.streaming = None
            if self[name]["STREAM_ON"] == "On":
                self.streaming = asyncio.create_task(self.stream())
            self.push(name, "Ok")
        else:
            self.push(name, "Ok")

    async def tick(self):
        if not self.connected or not self.cooled:
            return
        on = self["CCD_COOLER"]["COOLER_ON"] == "On"
        goal = self.target if on and self.target is not None else 18.4
        self.temperature += max(-1.5, min(1.5, (goal-self.temperature)*.4))
        self["CCD_TEMPERATURE"]["CCD_TEMPERATURE_VALUE"] = round(self.temperature, 1)
        self["CCD_COOLER_POWER"]["CCD_COOLER_VALUE"] = round(max(0, (18.4-self.temperature)*2.1)) if on else 0
        self.push("CCD_COOLER_POWER", "Ok")
        self.push("CCD_TEMPERATURE", "Ok" if abs(goal-self.temperature) < .5 else "Busy")

    def render(self, seconds):
        """A raw 16-bit frame of whatever the mount points at."""
        kind = next(key for key, value in self["CCD_FRAME_TYPE"].members.items() if value[1] == "On")
        offset = self["CCD_CONTROLS"]["Offset"]*10
        gain = 1+self["CCD_CONTROLS"]["Gain"]/100
        image = np.zeros((self.height, self.width, 3) if self.color else (self.height, self.width), np.float32)
        if kind == "FRAME_FLAT":
            yy, xx = np.mgrid[-1:1:self.height*1j, -1:1:self.width*1j]
            shade = (24000*seconds*gain*(1-.18*(xx**2+yy**2))).astype(np.float32)
            image += shade[..., None] if self.color else shade
        elif kind == "FRAME_LIGHT":
            ra, dec = self.hub.mount.actual()
            scale = 206.265*self.pitch/self.focal
            stars = sky_stars(ra, dec, scale*math.hypot(self.width, self.height)/7200+.1)
            east, north = project(stars[:, 0], stars[:, 1], ra, dec)
            turn = math.radians(self.angle+self.hub.rotator.angle*(self.name == MAIN))
            x = (self.width-1)/2+(-east*math.cos(turn)+north*math.sin(turn))/scale
            y = (self.height-1)/2-(north*math.cos(turn)+east*math.sin(turn))/scale
            blur = abs(self.hub.focuser.position-BEST_FOCUS)/150 if self.name != GUIDE else 0
            fwhm = math.hypot(2.6, blur)
            strength = stars[:, 2]*min(8, seconds)*gain*(3 if self.name == GUIDE else 1.3)
            tint = None
            if self.color:
                warm = stars[:, 3:4]
                tint = np.concatenate((.75+.5*warm, np.ones_like(warm), 1.25-.5*warm), axis=1)
            stamp_stars(image, x, y, strength, fwhm, tint)
            if self.color:
                clouds = nebula(image.shape[:2], np.random.default_rng(int(ra*4)*1000+int((dec+90)*4)))
                image += clouds[..., None]*np.array([1500, 640, 900], np.float32)*min(6, seconds)*gain/4
            image += 180*min(20, seconds)*gain
            POINTING.write_text(json.dumps({"ra": ra, "dec": dec, "scale": scale, "angle": math.degrees(turn)}))
        if self.color:
            raw = np.empty((self.height, self.width), np.float32)
            raw[::2, ::2], raw[::2, 1::2] = image[::2, ::2, 0], image[::2, 1::2, 1]
            raw[1::2, ::2], raw[1::2, 1::2] = image[1::2, ::2, 1], image[1::2, 1::2, 2]
            image = raw
        noise = self.rng.standard_normal(image.shape, np.float32)
        return np.clip(image+offset+noise*(9+np.sqrt(np.maximum(image, 0))*.6), 0, 65535).astype(np.uint16)

    def window(self, frame):
        area = self["CCD_FRAME"]
        x, y, width, height = (int(area[key]) for key in ("X", "Y", "WIDTH", "HEIGHT"))
        binning = int(self["CCD_BINNING"]["HOR_BIN"])
        frame = frame[y:y+height, x:x+width]
        if binning > 1:
            rows, columns = height//binning, width//binning
            frame = frame[:rows*binning, :columns*binning].reshape(rows, binning, columns, binning).mean((1, 3)).astype(np.uint16)
        return frame

    async def expose(self, seconds):
        await asyncio.sleep(min(seconds, 1.5 if self.name == GUIDE else 4))
        frame = await asyncio.to_thread(lambda: self.window(self.render(seconds)))
        header = fits.Header({"EXPTIME": seconds, "INSTRUME": self.name})
        output = io.BytesIO()
        fits.PrimaryHDU(frame, header).writeto(output)
        self.send_blob(output.getvalue(), ".fits")
        self["CCD_EXPOSURE"]["CCD_EXPOSURE_VALUE"] = 0
        self.push("CCD_EXPOSURE", "Ok")

    def send_blob(self, data, kind):
        self.hub.broadcast(f'<setBLOBVector device={quoteattr(self.name)} name="CCD1" state="Ok"><oneBLOB name="CCD1" '
                           f'size="{len(data)}" format="{kind}">{base64.b64encode(data).decode()}</oneBLOB></setBLOBVector>', blob=self.name)

    def planet(self):
        """A banded planet that wanders slightly, like real seeing and tracking error."""
        now = time.time()
        scale = 206.265*self.pitch/self.focal
        east, north = self.hub.mount.error()
        x = self.width/2+18*math.sin(now/7)-east/scale+self.rng.normal(0, .5)
        y = self.height/2+9*math.cos(now/9)-north/scale+self.rng.normal(0, .5)
        radius = 92.
        yy, xx = np.mgrid[:self.height, :self.width].astype(np.float32)
        u, v = (xx-x)/radius, (yy-y)/(radius*.935)
        distance = u*u+v*v
        shade = np.sqrt(np.clip(1-distance, 0, 1))**.55
        bands = .8+.13*np.cos(v*13+.4*np.sin(u*5))+.07*np.cos(v*29+1)
        spot = np.exp(-(((u-.35)/.2)**2+((v-.38)/.11)**2))
        light = np.clip(self["STREAMING_EXPOSURE"]["STREAMING_EXPOSURE_VALUE"]*2600, 0, 46)*1000*(1+self["CCD_CONTROLS"]["Gain"]/600)
        planes = [light*shade*bands*tint*(1-spot*drop) for tint, drop in ((1., .05), (.86, .3), (.66, .42))]
        for index in range(4):
            mx, my = x+radius*(2.1+index*1.05)*(-1)**index, y+6*index-8
            moon = np.exp(-(((xx-mx)**2+(yy-my)**2)/7))*light*.5
            planes = [plane+moon for plane in planes]
        raw = np.empty((self.height, self.width), np.float32)
        raw[::2, ::2], raw[::2, 1::2] = planes[0][::2, ::2], planes[1][::2, 1::2]
        raw[1::2, ::2], raw[1::2, 1::2] = planes[1][1::2, ::2], planes[2][1::2, 1::2]
        return np.clip(raw+600+self.rng.normal(0, 160, raw.shape), 0, 65535).astype(np.uint16)

    async def stream(self):
        while True:
            frame = await asyncio.to_thread(lambda: self.window(self.planet()))
            deep = self["STREAM_FULL_DEPTH"]["FULL_DEPTH_16BIT"] == "On"
            self.send_blob((frame if deep else (frame >> 8).astype(np.uint8)).tobytes(), ".stream")
            self["FPS"]["AVG_FPS"] = self["FPS"]["EST_FPS"] = 12.
            self.push("FPS", "Ok")
            await asyncio.sleep(.08)


class Mount(Device):
    interface = 1

    def __init__(self, hub):
        super().__init__(hub, MOUNT)
        # Apparent coordinates of the date, as INDI mounts report. Degrees.
        self.ra, self.dec, self.goal = 0., 89.9, None
        self.pulses = np.zeros(2)
        self.started = time.time()
        self.move = [0, 0]
        self.sidereal = 0.
        self.add(numbers("EQUATORIAL_EOD_COORD", {"RA": ("RA", 0, 0, 24, 0), "DEC": ("DEC", 90, -90, 90, 0)}, state="Ok"))
        self.add(numbers("GEOGRAPHIC_COORD", {"LAT": ("Latitude", 10, -90, 90, 0), "LONG": ("Longitude", 95, 0, 360, 0),
                                              "ELEV": ("Elevation", 0, -200, 10000, 0)}))
        self.add(Vector("Text", "TIME_UTC", {"UTC": ("UTC", time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())), "OFFSET": ("Offset", "0")}))
        self.add(switch("ON_COORD_SET", {"TRACK": "Track", "SLEW": "Slew", "SYNC": "Sync"}, "TRACK"))
        self.add(switch("TELESCOPE_ABORT_MOTION", {"ABORT": "Abort"}, None, rule="AtMostOne"))
        self.add(switch("TELESCOPE_TRACK_STATE", {"TRACK_ON": "On", "TRACK_OFF": "Off"}, "TRACK_ON"))
        self.add(switch("TELESCOPE_TRACK_MODE", {"TRACK_SIDEREAL": "Sidereal", "TRACK_LUNAR": "Lunar", "TRACK_SOLAR": "Solar",
                                                 "TRACK_CUSTOM": "Custom"}, "TRACK_SIDEREAL"))
        self.add(numbers("TELESCOPE_TRACK_RATE", {"TRACK_RATE_RA": ("RA", SIDEREAL, -100, 100, 0), "TRACK_RATE_DE": ("DE", 0, -100, 100, 0)}))
        self.add(switch("TELESCOPE_PARK", {"PARK": "Park", "UNPARK": "Unpark"}, "UNPARK"))
        self.add(switch("TELESCOPE_HOME", {"GO": "Go", "SET": "Set"}, None, rule="AtMostOne"))
        self.add(switch("TELESCOPE_PIER_SIDE", {"PIER_WEST": "West", "PIER_EAST": "East"}, "PIER_EAST", perm="ro"))
        self.add(switch("TELESCOPE_SLEW_RATE", {f"{n}x": label for n, label in ((1, "Guide"), (2, "Center"), (3, "Find"), (4, "Max"))}, "3x"))
        self.add(switch("TELESCOPE_MOTION_NS", {"MOTION_NORTH": "North", "MOTION_SOUTH": "South"}, None, rule="AtMostOne"))
        self.add(switch("TELESCOPE_MOTION_WE", {"MOTION_WEST": "West", "MOTION_EAST": "East"}, None, rule="AtMostOne"))
        self.add(numbers("TELESCOPE_TIMED_GUIDE_NS", {"TIMED_GUIDE_N": ("N", 0, 0, 5000, 1), "TIMED_GUIDE_S": ("S", 0, 0, 5000, 1)}))
        self.add(numbers("TELESCOPE_TIMED_GUIDE_WE", {"TIMED_GUIDE_W": ("W", 0, 0, 5000, 1), "TIMED_GUIDE_E": ("E", 0, 0, 5000, 1)}))
        self.add(numbers("GUIDE_RATE", {"GUIDE_RATE_WE": ("W/E", .5, .25, 1, .25), "GUIDE_RATE_NS": ("N/S", .5, .25, 1, .25)}))
        self.add(numbers("HORIZONTAL_COORD", {"ALT": ("Alt", 45, -90, 90, 0), "AZ": ("Az", 0, 0, 360, 0)}, perm="ro", state="Ok"))

    def error(self):
        """Periodic error, slow polar drift, seeing and guide corrections, in arcseconds east and north."""
        now = time.time()-self.started
        wave = 1.8*math.sin(now/19)+.6*math.sin(now/5.3)
        return np.array([wave, .012*(now % 600)])+self.pulses

    def actual(self):
        from astropy.coordinates import SkyCoord, TETE
        from astropy.time import Time
        east, north = self.error()
        place = SkyCoord(self.ra, self.dec, unit="deg", frame=TETE(obstime=Time.now())).icrs
        return float(place.ra.deg+east/3600/max(.05, math.cos(math.radians(self.dec)))) % 360, float(place.dec.deg+north/3600)

    def publish(self, state=None):
        self["EQUATORIAL_EOD_COORD"]["RA"], self["EQUATORIAL_EOD_COORD"]["DEC"] = self.ra/15 % 24, self.dec
        site = self["GEOGRAPHIC_COORD"]
        days = time.time()/86400-10957.5
        self.sidereal = (280.46061837+360.98564736629*days+site["LONG"]) % 360
        angle, dec, latitude = (math.radians(value) for value in (self.sidereal-self.ra, self.dec, site["LAT"]))
        altitude = math.asin(math.sin(dec)*math.sin(latitude)+math.cos(dec)*math.cos(latitude)*math.cos(angle))
        azimuth = math.atan2(-math.sin(angle)*math.cos(dec), math.sin(dec)*math.cos(latitude)-math.cos(dec)*math.sin(latitude)*math.cos(angle))
        self["HORIZONTAL_COORD"]["ALT"], self["HORIZONTAL_COORD"]["AZ"] = math.degrees(altitude), math.degrees(azimuth) % 360
        west = math.sin(angle) > 0
        self["TELESCOPE_PIER_SIDE"]["PIER_EAST"] = "On" if west else "Off"
        self["TELESCOPE_PIER_SIDE"]["PIER_WEST"] = "Off" if west else "On"
        self.push("TELESCOPE_PIER_SIDE", "Ok")
        self.push("HORIZONTAL_COORD")
        self.push("EQUATORIAL_EOD_COORD", state)

    async def changed(self, name, values):
        if name == "EQUATORIAL_EOD_COORD":
            goal = float(values["RA"])*15, float(values["DEC"])
            if self["ON_COORD_SET"]["SYNC"] == "On":
                self.ra, self.dec = goal
                self.publish("Ok")
            else:
                self.goal = goal
                self.pulses[:] = -self.error()+self.pulses
                self.publish("Busy")
        elif name in ("TELESCOPE_TIMED_GUIDE_NS", "TELESCOPE_TIMED_GUIDE_WE"):
            axis = 1 if name.endswith("NS") else 0
            plus, minus = ("TIMED_GUIDE_N", "TIMED_GUIDE_S") if axis else ("TIMED_GUIDE_E", "TIMED_GUIDE_W")
            milliseconds = float(values.get(plus, 0))-float(values.get(minus, 0))
            self.push(name, "Busy")
            asyncio.create_task(self.guide(name, axis, milliseconds))
        elif name in ("TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE"):
            keys = ("MOTION_NORTH", "MOTION_SOUTH") if name.endswith("NS") else ("MOTION_EAST", "MOTION_WEST")
            self.move[name.endswith("NS")] = sum(sign for key, sign in zip(keys, (1, -1), strict=True) if self[name][key] == "On")
            self.push(name, "Ok")
        elif name == "TELESCOPE_ABORT_MOTION":
            self.goal, self.move = None, [0, 0]
            self[name]["ABORT"] = "Off"
            self.push(name, "Ok")
            self.publish("Ok")
        elif name == "TELESCOPE_PARK":
            self.push(name, "Ok")
            if self[name]["PARK"] == "On":
                self["TELESCOPE_TRACK_STATE"]["TRACK_ON"], self["TELESCOPE_TRACK_STATE"]["TRACK_OFF"] = "Off", "On"
                self.push("TELESCOPE_TRACK_STATE", "Ok")
        elif name == "TELESCOPE_HOME":
            self.ra, self.dec, self.goal = (self.sidereal-90) % 360, 89.9, None
            self[name]["GO"] = "Off"
            self.publish("Ok")
            self.push(name, "Ok")
        else:
            self.push(name, "Ok")
            if name == "CONNECTION":
                self.publish("Ok")

    async def guide(self, name, axis, milliseconds):
        await asyncio.sleep(abs(milliseconds)/1000)
        rate = self["GUIDE_RATE"]["GUIDE_RATE_NS" if axis else "GUIDE_RATE_WE"]
        self.pulses[axis] += milliseconds/1000*rate*SIDEREAL
        for key in self[name].members:
            self[name][key] = 0
        self.push(name, "Ok")

    async def tick(self):
        if not self.connected:
            return
        moving = False
        if self.goal:
            step = 12.
            east = (self.goal[0]-self.ra+180) % 360-180
            north = self.goal[1]-self.dec
            moving = max(abs(east), abs(north)) > step
            if moving:
                self.ra = (self.ra+max(-step, min(step, east))) % 360
                self.dec += max(-step, min(step, north))
            else:
                (self.ra, self.dec), self.goal = self.goal, None
                # Like real drivers in Track mode, follow the target on arrival.
                self["TELESCOPE_TRACK_STATE"]["TRACK_ON"], self["TELESCOPE_TRACK_STATE"]["TRACK_OFF"] = "On", "Off"
                self.push("TELESCOPE_TRACK_STATE", "Ok")
        elif any(self.move):
            self.ra = (self.ra+self.move[0]*.2) % 360
            self.dec = max(-90, min(90, self.dec+self.move[1]*.2))
        self.publish("Busy" if moving else "Ok")


class Focuser(Device):
    interface = 8

    def __init__(self, hub):
        super().__init__(hub, FOCUSER)
        self.position, self.goal = 24300, None
        self.add(numbers("ABS_FOCUS_POSITION", {"FOCUS_ABSOLUTE_POSITION": ("Position", self.position, 0, 60000, 1)}, state="Ok"))
        self.add(numbers("REL_FOCUS_POSITION", {"FOCUS_RELATIVE_POSITION": ("Steps", 0, 0, 60000, 1)}))
        self.add(numbers("FOCUS_TEMPERATURE", {"TEMPERATURE": ("Temperature", 14.6, -50, 70, 0)}, perm="ro", state="Ok"))
        self.add(switch("FOCUS_ABORT_MOTION", {"ABORT": "Abort"}, None, rule="AtMostOne"))

    async def changed(self, name, values):
        if name == "ABS_FOCUS_POSITION":
            self.goal = int(float(values["FOCUS_ABSOLUTE_POSITION"]))
            self[name]["FOCUS_ABSOLUTE_POSITION"] = self.position
            self.push(name, "Busy")
        elif name == "FOCUS_ABORT_MOTION":
            self.goal = None
            self[name]["ABORT"] = "Off"
            self.push(name, "Ok")
        else:
            self.push(name, "Ok")

    async def tick(self):
        if self.connected and self.goal is not None:
            self.position += max(-2500, min(2500, self.goal-self.position))
            self["ABS_FOCUS_POSITION"]["FOCUS_ABSOLUTE_POSITION"] = self.position
            done = self.position == self.goal
            if done:
                self.goal = None
            self.push("ABS_FOCUS_POSITION", "Ok" if done else "Busy")


class Wheel(Device):
    interface = 16

    def __init__(self, hub):
        super().__init__(hub, WHEEL)
        names = ("Luminance", "Red", "Green", "Blue", "H-alpha", "OIII", "SII")
        self.add(numbers("FILTER_SLOT", {"FILTER_SLOT_VALUE": ("Slot", 1, 1, len(names), 1)}, state="Ok"))
        self.add(Vector("Text", "FILTER_NAME", {f"FILTER_SLOT_NAME_{index+1}": (f"Slot {index+1}", name) for index, name in enumerate(names)}))

    async def changed(self, name, values):
        if name == "FILTER_SLOT":
            self.push(name, "Busy")
            await asyncio.sleep(.8)
        self.push(name, "Ok")


class Rotator(Device):
    interface = 4096

    def __init__(self, hub):
        super().__init__(hub, ROTATOR)
        self.angle = 12.
        self.add(numbers("ABS_ROTATOR_ANGLE", {"ANGLE": ("Angle", self.angle, 0, 360, .01)}, state="Ok"))

    async def changed(self, name, values):
        if name == "ABS_ROTATOR_ANGLE":
            self.push(name, "Busy")
            await asyncio.sleep(1)
            self.angle = self[name]["ANGLE"]
        self.push(name, "Ok")


class Power(Device):
    interface = 1 << 18

    def __init__(self, hub):
        super().__init__(hub, POWER)
        self["CONNECTION"]["CONNECT"], self["CONNECTION"]["DISCONNECT"] = "On", "Off"
        self["CONNECTION"].state = "Ok"
        self.add(Vector("Switch", "POWER_CHANNELS", {f"POWER_CHANNEL_{n}": (label, "On" if n < 4 else "Off") for n, label in
                                                     enumerate(("Mount", "Main camera", "Dew heater", "Spare"), 1)}, rule="AnyOfMany", state="Ok"))
        self.add(Vector("Switch", "USB_PORTS", {f"PORT_{n}": (f"USB {n}", "On") for n in range(1, 5)}, rule="AnyOfMany", state="Ok"))
        self.add(switch("STATE_SAVE", {"SAVE_STATE": "Save", "DISABLE_SAVE": "Do not save"}, "SAVE_STATE"))
        self.add(numbers("POWER_SENSORS", {"SENSOR_VOLTAGE": ("Voltage", 12.7, 0, 30, 0), "SENSOR_CURRENT": ("Current", 3.4, 0, 30, 0),
                                           "SENSOR_POWER": ("Power", 43.2, 0, 400, 0)}, perm="ro", state="Ok"))

    async def tick(self):
        self.push("POWER_SENSORS", "Ok")


class Weather(Device):
    interface = 128

    def __init__(self, hub):
        super().__init__(hub, WEATHER)
        self["CONNECTION"]["CONNECT"], self["CONNECTION"]["DISCONNECT"] = "On", "Off"
        self["CONNECTION"].state = "Ok"
        self.add(Vector("Light", "WEATHER_STATUS", {"WEATHER_CLOUDS": ("Clouds", "Ok")}, state="Ok"))
        # Not a real driver control. Lets a test bring in clouds.
        self.add(switch("SIMULATE", {"CLEAR": "Clear", "CLOUDY": "Cloudy"}, "CLEAR"))

    async def changed(self, name, values):
        self.push(name, "Ok")
        if name == "SIMULATE":
            state = "Alert" if self[name]["CLOUDY"] == "On" else "Ok"
            self["WEATHER_STATUS"]["WEATHER_CLOUDS"] = state
            self.push("WEATHER_STATUS", state)


class Hub:
    def __init__(self):
        self.clients = {}
        self.mount, self.focuser, self.rotator = Mount(self), Focuser(self), Rotator(self)
        self.devices = {device.name: device for device in (
            Camera(self, MAIN, 1560, 1040, 3.76, 348, color=True, cooled=True),
            Camera(self, PLANET, 960, 540, 2.9, 2032, color=True, video=True),
            Camera(self, GUIDE, 640, 480, 3.75, 240, color=False, angle=31),
            self.mount, self.focuser, Wheel(self), self.rotator, Power(self), Weather(self))}

    def broadcast(self, text, blob=None):
        data = text.encode()+b"\n"
        for writer, wanted in list(self.clients.items()):
            if blob is None or wanted.get(blob) in ("Also", "Only"):
                # A slow viewer loses video frames instead of exhausting memory.
                if blob and writer.transport.get_write_buffer_size() > 60_000_000:
                    continue
                writer.write(data)

    async def client(self, reader, writer):
        self.clients[writer] = {}
        parser = ET.XMLPullParser(("start", "end"))
        parser.feed("<stream>")
        depth = 0
        try:
            while data := await reader.read(65536):
                parser.feed(data)
                for event, element in parser.read_events():
                    depth += 1 if event == "start" else -1
                    if event == "end" and depth == 1:
                        self.message(writer, element)
        except (ConnectionError, ET.ParseError):
            pass
        finally:
            self.clients.pop(writer, None)
            writer.close()

    def message(self, writer, element):
        name = element.get("device")
        if element.tag == "getProperties":
            for device in self.devices.values():
                if name in (None, device.name):
                    for vector in device.vectors.values():
                        if element.get("name") in (None, vector.name):
                            writer.write(vector.define(device.name).encode()+b"\n")
        elif element.tag == "enableBLOB":
            self.clients[writer][name] = (element.text or "").strip()
        elif element.tag.startswith("new") and name in self.devices:
            values = {item.get("name"): (item.text or "").strip() for item in element}
            asyncio.create_task(self.devices[name].receive(element.get("name"), values))

    async def tick(self):
        while True:
            for device in self.devices.values():
                await device.tick()
            await asyncio.sleep(.5)

    async def serve(self, port):
        server = await asyncio.start_server(self.client, "127.0.0.1", port)
        print(f"Simulated observatory ready on 127.0.0.1:{port}", flush=True)
        async with server:
            await asyncio.gather(server.serve_forever(), self.tick())


if __name__ == "__main__":
    options = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    options.add_argument("--port", type=int, default=7624)
    asyncio.run(Hub().serve(options.parse_args().port))
