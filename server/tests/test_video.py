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
