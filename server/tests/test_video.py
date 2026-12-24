import asyncio
from contextlib import suppress
import os
import shutil
import socket
import struct
import subprocess

import numpy as np
import pytest

from astroapp import acquisition, local_indi, video
from astroapp.video_ser import SerWriter
from astroapp.video_tracking import PlanetaryTracker, TargetLost, centroid, limb_center


def test_ser_pixels_and_index(tmp_path):
    output = tmp_path / "capture.ser"
    writer = SerWriter(output, 8, 2, 16, "RGGB", "Camera")
    pixels = np.arange(16, dtype=np.uint16).reshape(2, 8) * 257
    writer.write(pixels, 1700000000000000000)
    assert not output.exists()
    assert writer.close() == output
    data = output.read_bytes()
    assert struct.unpack_from("<14s7I", data) == (b"LUCAM-RECORDER", 0, 8, 0, 8, 2, 16, 1)
    np.testing.assert_array_equal(np.frombuffer(data[178:-8], dtype="<u2"), pixels.ravel())
    assert len(data) == 178 + 32 + 8


def test_planet_centroid_and_cloud():
    y, x = np.indices((220, 320))
    planet = np.where((x-137)**2 + (y-92)**2 < 15**2, 150, 3).astype(np.uint8)
    assert centroid(planet) == pytest.approx((137, 92), abs=.2)
    with pytest.raises(TargetLost):
        centroid(np.zeros_like(planet))


def test_limb_fit_and_feature_crop():
    y, x = np.indices((240, 320))
    disk = np.where((x-180)**2 + (y-108)**2 < 100**2, 190, 10).astype(np.uint8)
    disk[:, :170] = 10
    assert limb_center(disk, 100) == pytest.approx((180, 108), abs=5)
    pixels = np.random.default_rng(1).integers(0, 255, (240, 320), dtype=np.uint8)
    tracker = PlanetaryTracker()
    tracker.lock(pixels, 120, 105)
    shifted = np.roll(pixels, (4, -7), axis=(0,1))
    assert tracker.feature(shifted) == pytest.approx((113, 109), abs=.3)
    roi = video.ROI(x=0, y=0, width=80, height=40)
    crop, x0, y0 = video.crop_at(roi, pixels, (500, 500))
    assert (crop.shape, x0, y0) == ((40, 80), 240, 200)


def test_solar_requires_matching_acknowledgment(monkeypatch):
    settings = video.Selection(mode="solar", target="sun", method="disk", solar_permit="test")
    with pytest.raises(ValueError, match="Acknowledge"):
        settings.verify("session")
    monkeypatch.setitem(video.SOLAR_PERMITS, "test", ("session", float("inf")))
    settings.verify("session")
    with pytest.raises(ValueError, match="Acknowledge"):
        settings.verify("other")
    invalid = settings.model_copy(update={"mode":"planetary"})
    with pytest.raises(ValueError, match="Select a target"):
        invalid.verify("session")


@pytest.mark.skipif(not (shutil.which("indiserver") and shutil.which("indi_simulator_ccd")),
                    reason="INDI CCD simulator is not installed")
def test_official_indi_video_stream(monkeypatch, tmp_path):
    with socket.socket() as endpoint:
        endpoint.bind(("127.0.0.1", 0))
        port = endpoint.getsockname()[1]
    drivers = ["indi_simulator_ccd"]
    if shutil.which("indi_simulator_telescope"):
        drivers.append("indi_simulator_telescope")
    process = subprocess.Popen(
        ["indiserver", "-p", str(port), "-u", str(tmp_path/"indi.sock"), *drivers],
        env={**os.environ, "HOME":str(tmp_path)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )

    async def exercise():
        backend = local_indi.Client()
        backend.indiport = port
        monkeypatch.setattr(local_indi, "client", backend)
        task = asyncio.create_task(backend.asyncrun())
        try:
            async with asyncio.timeout(12):
                while not (device := backend.get("CCD Simulator")):
                    await asyncio.sleep(.1)
                await local_indi.send(backend, device, "CONNECTION", {"CONNECT":"On","DISCONNECT":"Off"}, wait=False)
                while not local_indi.device_connected(device):
                    await asyncio.sleep(.1)
            monkeypatch.setattr(acquisition, "server_url", lambda _: local_indi.URL)
            monkeypatch.setattr(acquisition, "coordinator", acquisition.Coordinator())
            mount = None
            if len(drivers) == 2:
                async with asyncio.timeout(8):
                    while not (mount := backend.get("Telescope Simulator")) or "CONNECTION" not in mount:
                        await asyncio.sleep(.1)
                    await local_indi.send(backend,mount,"CONNECTION",{"CONNECT":"On","DISCONNECT":"Off"},wait=False)
                    while not local_indi.device_connected(mount) or "TELESCOPE_MOTION_NS" not in mount:
                        await asyncio.sleep(.1)
                    if local_indi.writable_vector(mount,"TELESCOPE_PARK").get("PARK") == "On":
                        await local_indi.send(backend,mount,"TELESCOPE_PARK",{"UNPARK":"On"},wait=False)
                        while local_indi.writable_vector(mount,"TELESCOPE_PARK").get("UNPARK") != "On":
                            await asyncio.sleep(.1)
            monkeypatch.setattr(local_indi, "selected", lambda _,path:
                (backend,mount,"telescope",path.split("/")[-1]) if "/telescope/" in path else
                (backend,device,"camera",path.split("/")[-1]))
            camera = video.CameraROIController(1, 1)
            settings = video.RecordingRequest(server=1,camera=1,mode="planetary",target="jupiter",method="planet",
                                              exposure_ms=50, roi={"x":0,"y":0,"width":320,"height":240})
            try:
                roi = await camera.start(settings)
                output = tmp_path/"simulator.ser"
                writer = SerWriter(output, roi.width, roi.height, 16, None, camera.name)
                try:
                    for index in range(4):
                        frame, stamp = await camera.frame(16)
                        assert frame.shape == (roi.height, roi.width)
                        writer.write(frame, stamp)
                        if index == 0 and mount is not None:
                            async with video.reserve_camera(local_indi.URL,1):
                                token = await acquisition.start_mount_hold(1,2,acquisition.MountHoldCommand(direction="up"))
                                task = acquisition.coordinator.manual_hold.task
                                await acquisition.update_mount_hold(token["id"],"stop")
                                await task
                finally:
                    writer.close()
                assert output.stat().st_size == 178 + 4*(320*240*2+8)
            finally:
                await camera.stop()
            native_camera = video.CameraROIController(1,1)
            try:
                await native_camera.start(settings.model_copy(update={"roi":None}))
                frame, _ = await native_camera.frame(16)
                assert frame.shape == (native_camera.height,native_camera.width)
            finally:
                await native_camera.stop()
        finally:
            backend.shutdown()
            await task

    try:
        asyncio.run(exercise())
    finally:
        process.terminate()
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=4)
        if process.poll() is None:
            process.kill()
            process.wait()


def test_video_role_and_solar_gate(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from astroapp.main import app
    from astroapp.security import initialize_admin

    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"state.sqlite"))
    with TestClient(app) as client:
        assert client.get("/api/video/status").status_code == 401
        initialize_admin("test-password-long-enough")
        assert client.post("/api/login", json={"password":"test-password-long-enough"}).is_success
        assert client.get("/api/video/status").is_success
        settings = {"server":1,"camera":1,"mode":"solar","target":"sun","method":"disk","exposure_ms":5}
        assert client.post("/api/video/start/preview",json=settings).status_code == 409
        assert client.post("/api/video/tracking",json={"server":1,"mount":1,"mode":"solar"}).status_code == 403
        assert client.post("/api/video/solar/acknowledge",json={}).json()["permit"]
        assert client.post("/api/accounts",json={
            "username":"visitor","password":"test-visitor-password","role":"viewer",
        }).status_code == 201
        client.post("/api/logout")
        assert client.post("/api/login",json={"username":"visitor","password":"test-visitor-password"}).is_success
        assert client.get("/api/video/status").is_success
        assert client.post("/api/video/solar/acknowledge",json={}).status_code == 403


@pytest.mark.parametrize("matrix",[
    [[1,0],[0,1]],[[-1,0],[0,-1]],[[0,1],[1,0]],
])
def test_visual_centering_handles_inversion_and_rotation(matrix):
    response = np.array(matrix,dtype=float)
    offset = np.array([38.,-22.])
    correction = video.SolarSystemAutoCenter.correction(offset,response,100)
    np.testing.assert_allclose(offset+response@np.array(correction),[0,0],atol=.001)
    assert np.linalg.norm(video.SolarSystemAutoCenter.correction(offset,response,10)) == pytest.approx(10)


@pytest.mark.parametrize("body",["mercury","venus","mars","jupiter","saturn","uranus","neptune","moon","sun"])
def test_video_body_reaches_apparent_coordinates(body):
    import astropy.units as units
    from astropy.coordinates import AltAz, EarthLocation, TETE, get_body
    from astropy.time import Time
    from astropy.utils import iers

    site = EarthLocation.from_geodetic(-84.0706, 9.9346, 1230)
    stamp = Time("2026-12-15T01:36:06")
    with iers.conf.set_temp("auto_download", False):
        direction,distance = video.topocentric(body,site,stamp)
        observed = get_body(body,stamp,site,ephemeris="builtin")
        frame = TETE(obstime=stamp,location=site)
        assert direction.transform_to(frame).separation(observed.transform_to(frame)).arcsec < .01
        if body == "moon":
            altaz = direction.transform_to(AltAz(obstime=stamp,location=site))
            assert altaz.az.deg == pytest.approx(249.275,abs=.01)
            assert altaz.alt.deg == pytest.approx(32.145,abs=.01)
        if body in {"moon","sun"}:
            assert video.apparent_radius(body,distance,3.76,700) > 500


def test_camera_reservation_does_not_lock_mount(monkeypatch):

    coordinator = acquisition.Coordinator()
    monkeypatch.setattr(acquisition,"coordinator",coordinator)
    monkeypatch.setattr(acquisition,"server_url",lambda _:local_indi.URL)

    async def get(url,path):
        if path.endswith("/motioncontrols"):
            return {"tracking_mode":"lunar"}
        return not path.endswith("/slewing")

    async def put(*args,**kwargs):
        pass

    monkeypatch.setattr(local_indi,"get",get)
    monkeypatch.setattr(local_indi,"put",put)

    async def exercise():
        camera = (local_indi.URL,22)
        coordinator.active["still"] = (None,(local_indi.URL,23),None,None)
        async with video.reserve_camera(*camera):
            assert coordinator.mount_job is None
            assert (await acquisition.set_mount_setting(2,3,"trackingmode",Mode="lunar"))["tracking_mode"] == "lunar"
            with pytest.raises(ValueError,match="already in use"):
                async with video.reserve_camera(*camera):
                    pass
            coordinator.mount_job = "manual-hold"
            async with video.reserve_camera(local_indi.URL,24):
                assert coordinator.mount_job == "manual-hold"
            assert coordinator.mount_job == "manual-hold"
        assert not coordinator.video_cameras

    asyncio.run(exercise())


@pytest.mark.parametrize("focal_length", [2032, 5981.685])
def test_visual_centering_keeps_calibration_moves_inside_narrow_field(focal_length):
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    from astropy.time import Time

    target = SkyCoord(120 * u.deg, 0 * u.deg)
    scale = 206.265 * 2.9 / focal_length
    initial = target.spherical_offsets_by(-28 * scale * u.arcsec, 14 * scale * u.arcsec)

    class Mount(video.motion.Mount):
        sky = initial

        async def read(self, member):
            raise ValueError("This mount exposes only slew commands")

        async def current(self):
            position = self.to_driver(self.sky, Time.now())
            return position.ra.hour, position.dec.deg

        async def check_target_altitude(self, goal):
            pass

        async def slew(self, goal, stop, **settings):
            assert self.sky.separation(goal).arcsec < 45 * scale
            self.sky = SkyCoord(goal.icrs.frame)

    mount = Mount(local_indi.URL, video.motion.MountConfig(
        server_id=1, number=1, latitude=10, longitude=-84, elevation=1200))
    mount.system = 1

    class Camera:
        pitch = 2.9
        window = video.ROI(x=0, y=0, width=160, height=120)

        async def stop(self):
            pass

        async def frame(self, depth):
            east, north = mount.sky.spherical_offsets_to(target)
            x = 79.5 + east.arcsec / scale
            y = 59.5 + north.arcsec / scale
            assert 8 < x < 152 and 8 < y < 112
            yy, xx = np.mgrid[:120, :160]
            return (100 + 30000 * np.exp(-((xx-x)**2 + (yy-y)**2) / 8)).astype("uint16"), 1

        async def first_frame(self, settings, allow_snapshot):
            return self.window, await self.frame(16)

    async def exercise():
        camera = Camera()
        camera.queue = asyncio.Queue()
        body = video.CenterRequest(mode="planetary", target="saturn", method="planet", server=1, camera=1, exposure_ms=50,
                                   focal_length=focal_length, tolerance=3)
        return await video.SolarSystemAutoCenter.center(camera, body, mount, None, asyncio.Event())

    assert asyncio.run(exercise()) <= 3


def test_resolved_saturn_rejects_specks_and_accepts_expected_disk():
    y, x = np.mgrid[:160, :220]
    image = np.full(x.shape, 500, dtype=np.float32)
    image[70, 100] = 6000
    with pytest.raises(TargetLost):
        PlanetaryTracker().measure(image, "planet", radius=27)
    image[((x - 155) / 28)**2 + ((y - 90) / 23)**2 <= 1] += 800
    assert PlanetaryTracker().measure(image, "planet", radius=27) == pytest.approx((155, 90), abs=.5)


def test_partial_lunar_contour_and_planet_ephemeris_reject_wrong_source():
    from astroapp.video_tracking import planet_near
    y,x=np.mgrid[:240,:320]
    # Only the left portion of the limb is visible, true center is off frame.
    disk=((x-370)**2+(y-115)**2<170**2)
    image=(100+disk*1800).astype(np.float32)
    assert limb_center(image,170)==pytest.approx((370,115),abs=5)
    star_field=(100+1000*np.exp(-((x-230)**2+(y-115)**2)/8)).astype(np.float32)
    with pytest.raises(TargetLost):
        planet_near(star_field,(140,115),radius=3,tolerance=6)
    star_field+=600*np.exp(-((x-142)**2+(y-114)**2)/8)
    assert planet_near(star_field,(140,115),radius=3,tolerance=6)==pytest.approx((142,114),abs=1)


def test_planet_center_requires_wcs_and_actual_source(monkeypatch):
    from astropy.coordinates import SkyCoord, EarthLocation
    from astropy.time import Time
    from astropy.wcs import WCS
    import astropy.units as u

    class Controller:
        url=local_indi.URL
        pitch=3.76
        width,height=240,180
        sensor=video.ROI(x=0,y=0,width=width,height=height)
        window=sensor
        device={}
        bayer=None
        async def update(self,*args): pass
        async def start_snapshots(self,settings): pass
        async def stop(self): pass
        async def snapshot(self,timeout):
            y,x=np.mgrid[:180,:240]
            frame=np.full((180,240),100,dtype=np.float32)
            if visible:
                frame+=20000*np.exp(-((x-119.5)**2+(y-89.5)**2)/8)
            return frame.astype(np.uint16),0
    class Camera:
        def __init__(self,*args): pass
        async def read(self,key):
            return {"exposuremin":.001,"exposuremax":300}[key]
    class Mount:
        location=EarthLocation.from_geodetic(-84,10)
    target=SkyCoord(120*u.deg,20*u.deg,frame="icrs")
    distance=20*u.au
    wcs=WCS(naxis=2)
    wcs.wcs.ctype=["RA---TAN","DEC--TAN"]
    wcs.wcs.crval=[target.ra.deg,target.dec.deg]
    wcs.wcs.crpix=[120.5,90.5]
    wcs.wcs.cdelt=[-1/3600,1/3600]
    async def probe(*args,**kwargs):
        return {"wcs":dict(wcs.to_header()),"scale_arcsec_per_pixel":[1,1]},Time.now().utc.to_datetime()
    monkeypatch.setattr(video.shutil,"which",lambda *_:"solve-field")
    monkeypatch.setattr(video.acq,"Camera",Camera)
    monkeypatch.setattr(video.motion,"probe",probe)
    monkeypatch.setattr(video,"topocentric",lambda *_:(target,distance))
    monkeypatch.setattr(video,"preview_white_balance_enabled",lambda *_:False)
    monkeypatch.setattr(video,"run",video.VideoRun())
    body=video.CenterRequest(mode="planetary",target="neptune",method="planet",server=1,camera=1,
                             exposure_ms=50,focal_length=775,center=True)
    visible=True
    assert asyncio.run(video.plate_center_body(Controller(),body,Mount(),asyncio.Event())) < 1
    visible=False
    with pytest.raises(ValueError,match="no planetary disk"):
        asyncio.run(video.plate_center_body(Controller(),body,Mount(),asyncio.Event()))


def test_lunar_disk_visual_center_corrects_actual_mount_offset():
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    from astropy.time import Time

    target=SkyCoord(120*u.deg,0*u.deg)
    scale=206.265*2.9/700
    initial=target.spherical_offsets_by(-24*scale*u.arcsec,12*scale*u.arcsec)

    class Mount(video.motion.Mount):
        sky=initial
        async def read(self,_):
            raise ValueError("Mount exposes equatorial slews")
        async def current(self):
            return self.sky.ra.hour,self.sky.dec.deg
        async def check_target_altitude(self,_): pass
        async def slew(self,goal,stop,**kwargs):
            self.sky=SkyCoord(goal.icrs.frame)
    mount=Mount(local_indi.URL,video.motion.MountConfig(server_id=1,number=1,latitude=10,longitude=-84,elevation=0))
    mount.system=2

    class Camera:
        pitch=2.9
        window=video.ROI(x=0,y=0,width=240,height=180)
        async def stop(self): pass
        async def frame(self,depth):
            east,north=mount.sky.spherical_offsets_to(target)
            x,y=119.5+east.arcsec/scale,89.5+north.arcsec/scale
            yy,xx=np.mgrid[:180,:240]
            return (100+30000*(((xx-x)**2+(yy-y)**2)<32**2)).astype(np.uint16),1
        async def first_frame(self,settings,allow_snapshot):
            return self.window,await self.frame(16)
    async def exercise():
        camera=Camera()
        camera.queue=asyncio.Queue()
        body=video.CenterRequest(mode="lunar",target="moon",method="disk",server=1,camera=1,
                                 exposure_ms=10,focal_length=700,tolerance=4,center=True)
        result=await video.SolarSystemAutoCenter.center(camera,body,mount,32,asyncio.Event())
        assert result<=4
        assert mount.sky.separation(target).arcsec<=5*scale
    asyncio.run(exercise())


def test_planetary_center_recovers_using_nearby_solved_field(monkeypatch):
    from astropy.coordinates import SkyCoord
    from astropy.time import Time
    from astropy.wcs import WCS
    from fastapi import HTTPException
    import astropy.units as u

    target=SkyCoord(120*u.deg,10*u.deg,frame="icrs")
    class Mount(video.motion.Mount):
        sky=target
        async def read(self,member):
            raise ValueError("No optional mount properties")
        async def current(self):
            return self.sky.ra.hour,self.sky.dec.deg
        async def check_target_altitude(self,goal): pass
        async def slew(self,goal,stop,**kwargs):
            self.sky=SkyCoord(goal.icrs.frame)
    mount=Mount(local_indi.URL,video.motion.MountConfig(server_id=1,number=1,latitude=10,longitude=-84,elevation=0))
    mount.system=2
    class Controller:
        url=local_indi.URL
        pitch=3.76
        width,height=240,180
        sensor=video.ROI(x=0,y=0,width=width,height=height)
        window=sensor
        device={}
        bayer=None
        async def update(self,*args): pass
        async def start_snapshots(self,settings): pass
        async def stop(self): pass
        async def snapshot(self,timeout):
            assert mount.sky.separation(target).arcsec<1
            y,x=np.mgrid[:180,:240]
            return (100+20000*np.exp(-((x-119.5)**2+(y-89.5)**2)/8)).astype(np.uint16),1
    class Camera:
        def __init__(self,*args): pass
        async def read(self,key): return {"exposuremin":.001,"exposuremax":300}[key]
    attempts=[]
    async def probe(*args,**kwargs):
        attempts.append(mount.sky.separation(target).deg)
        if attempts[-1]<.1:
            raise HTTPException(422,"Only one usable star")
        wcs=WCS(naxis=2)
        wcs.wcs.ctype=["RA---TAN","DEC--TAN"]
        wcs.wcs.crval=[mount.sky.ra.deg,mount.sky.dec.deg]
        wcs.wcs.crpix=[120.5,90.5]
        wcs.wcs.cdelt=[-1/3600,1/3600]
        return {"wcs":dict(wcs.to_header()),"scale_arcsec_per_pixel":[1,1]},Time.now().utc.to_datetime()
    monkeypatch.setattr(video.shutil,"which",lambda *_:"solve-field")
    monkeypatch.setattr(video.acq,"Camera",Camera)
    monkeypatch.setattr(video.motion,"probe",probe)
    monkeypatch.setattr(video,"topocentric",lambda *_:(target,20*u.au))
    monkeypatch.setattr(video,"run",video.VideoRun())
    body=video.CenterRequest(mode="planetary",target="neptune",method="planet",server=1,camera=1,
                             exposure_ms=50,focal_length=775,center=True)
    details={}
    assert asyncio.run(video.plate_center_body(Controller(),body,mount,asyncio.Event(),details))<1
    assert len(attempts)==4 and attempts[-1]>.1
    assert "nearby star-field" in details["centering_method"]


@pytest.mark.parametrize("body", ["moon", "saturn", "sun"])
def test_video_goto_works_with_offline_aged_iers_predictions(monkeypatch, body):
    from astropy.coordinates import AltAz, EarthLocation
    from astropy.time import Time
    from astropy.utils import iers

    table = iers.IERS_Auto.open()
    stamp = Time(table.meta["predictive_mjd"] + 45, format="mjd")
    monkeypatch.setattr(table, "_time_now", stamp, raising=False)
    assert not iers.conf.auto_download
    assert iers.conf.auto_max_age is None
    location = EarthLocation.from_geodetic(-84.0706, 9.9346, 1230)
    direction, _ = video.topocentric(body, location, stamp)
    result = direction.transform_to(AltAz(obstime=stamp, location=location))
    assert np.isfinite([result.alt.deg, result.az.deg]).all()


def test_tracking_roi_tries_smaller_live_window_after_failed_readout(monkeypatch):
    controller = object.__new__(video.CameraROIController)
    controller.width, controller.height = 6256, 4176
    controller.sensor = video.ROI(x=0,y=0,width=6256,height=4176)
    controller.name = "test camera"
    windows = []
    async def start(settings, *, tracking_window=None):
        windows.append(tracking_window)
        controller.window = tracking_window
        return settings.roi
    async def stop():
        pass
    async def frame(depth,timeout):
        if len(windows)==1:
            raise ValueError("No video frames arrived from the camera")
        return np.zeros((controller.window.height,controller.window.width),dtype=np.uint16),1
    monkeypatch.setattr(controller,"alignment",lambda:[2,2,8,2])
    monkeypatch.setattr(controller,"start",start)
    monkeypatch.setattr(controller,"stop",stop)
    monkeypatch.setattr(controller,"frame",frame)
    settings=video.RecordingRequest(server=1,camera=1,mode="planetary",target="jupiter",method="planet",
                                    exposure_ms=10,roi={"x":2000,"y":1600,"width":640,"height":480},track_roi=True)
    roi,(pixels,_) = asyncio.run(controller.first_frame(settings,allow_snapshot=False))
    assert roi==settings.roi
    assert len(windows)==2 and windows[1].width>roi.width
    assert pixels.shape == (windows[1].height,windows[1].width)


@pytest.mark.parametrize("filtered", [False, True])
def test_video_sequence_records_two_independent_files(monkeypatch,tmp_path,filtered):
    from contextlib import asynccontextmanager
    import time
    @asynccontextmanager
    async def reserve(*args):
        yield
    class Camera:
        name="Mock camera"
        bayer=None
        snapshotting=False
        preview_note=""
        dropped=0
        window=video.ROI(x=0,y=0,width=32,height=24)
        async def first_frame(self,settings,allow_snapshot):
            return self.window,await self.frame(16)
        async def frame(self,depth):
            await asyncio.sleep(.08)
            return np.full((24,32),1000,dtype=np.uint16),time.time_ns()
        def max_rate(self):
            return 12
        async def stop(self):
            pass
    paths=[]
    names=[]
    selected=[]
    async def prepare_filter(url,wheel,slot,stop):
        selected.append(slot)
        return slot,("Red","Blue")[slot],0
    monkeypatch.setattr(acquisition,"prepare_filter",prepare_filter)
    monkeypatch.setattr(acquisition,"coordinator",acquisition.Coordinator())
    def path(body,stack):
        names.append(body)
        result=tmp_path/f"video-{len(paths)}.ser"
        paths.append(result)
        return result,tmp_path,result.name
    monkeypatch.setattr(video,"reserve_camera",reserve)
    monkeypatch.setattr(video,"CameraROIController",lambda *_:Camera())
    monkeypatch.setattr(video,"record_path",path)
    monkeypatch.setattr(video,"storage_space",lambda *_:None)
    monkeypatch.setattr(video,"preview_white_balance_enabled",lambda *_:False)
    monkeypatch.setattr(acquisition,"server_url",lambda *_:"test")
    monkeypatch.setattr(acquisition,"check_storage_mount",lambda:None)
    monkeypatch.setattr(video,"run",video.VideoRun())
    async def exercise():
        settings=video.RecordingRequest(server=1,camera=1,mode="planetary",target="jupiter",method="planet",
                                        exposure_ms=10,seconds=1,count=2,interval_seconds=.4)
        if filtered:
            settings = settings.model_copy(update={"filterwheel":2,"groups":[
                video.VideoGroup(filter_slot=slot,exposure_ms=20+slot,gain=5,seconds=1,count=1) for slot in range(2)]})
        await video.begin_capture("record",settings)
        async with asyncio.timeout(5):
            while video.run.state!="Waiting between videos":
                await asyncio.sleep(.02)
            assert video.run.completed_videos==1
            assert video.run.pause_until is not None
            assert paths[0].is_file() and len(paths)==1
            assert video.run.pause_until-time.time() > .25
            deadline=video.run.pause_until
            while time.time()<deadline-.04:
                assert len(paths)==1
                await asyncio.sleep(.02)
        await asyncio.wait_for(video.run.task,5)
        assert video.run.state=="Completed"
        assert video.run.completed_videos==2
        assert len(paths)==2 and all(p.is_file() for p in paths)
        if filtered:
            assert selected == [0,1]
            assert names == ["jupiter_Red","jupiter_Blue"]
            assert acquisition.coordinator.video_filterwheel is None
    asyncio.run(exercise())


def test_prominence_view_suppresses_disk_without_mutating_raw():
    from astroapp.video_tracking import prominence_view
    y,x=np.mgrid[:180,:240]
    raw=np.full((180,240),115,dtype=np.uint16)
    raw[(x-120)**2+(y-100)**2<64**2]=47000
    raw[25:31,105:132]=900
    original=raw.copy()
    preview=prominence_view(raw,120,100,64)
    assert preview[100,120]==0
    assert preview[27,120]>200
    assert preview[10,10]==0
    np.testing.assert_array_equal(raw,original)


@pytest.mark.parametrize("metric",["edges","fourier"])
def test_video_autofocus_recovers_detail_peak(monkeypatch,metric):
    import time
    from scipy.ndimage import gaussian_filter
    state=video.VideoRun()
    state.focus_status={"state":"Preparing","samples":[]}
    state.mode="lunar"
    state.exposure_ms=1
    monkeypatch.setattr(video,"run",state)
    monkeypatch.setattr(acquisition,"coordinator",acquisition.Coordinator())
    y,x=np.mgrid[:100,:120]
    texture=4000+1100*np.sin(x*.58)*np.cos(y*.47)+700*np.cos((x+y)*.85)
    position=1000

    class Focuser:
        url="fixture"
        base="/focuser/"
        async def move(self,target,stop):
            nonlocal position
            position=target
    class Source:
        window=video.ROI(x=0,y=0,width=120,height=100)

    async def exercise():
        source=state.source=Source()
        async def produce():
            while True:
                image=gaussian_filter(texture,.45+abs(position-1040)/22)
                state.raw=image.astype(np.uint16),time.time_ns()
                await asyncio.sleep(.015)
        producer=asyncio.create_task(produce())
        try:
            request=video.VideoFocusRequest(server=1,camera=1,focuser=2,step=20,steps_each_side=4,frames=3,
                                            method=metric,feature_x=60,feature_y=50)
            await asyncio.wait_for(video.focus_video(request,Focuser(),1000,source,asyncio.Event()),10)
        finally:
            producer.cancel()
            with suppress(asyncio.CancelledError):
                await producer
    asyncio.run(exercise())
    assert state.focus_status["state"]=="Completed",state.focus_status
    assert position==pytest.approx(1040,abs=5)
