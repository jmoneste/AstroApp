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
    process = subprocess.Popen(
        ["indiserver", "-p", str(port), "-u", str(tmp_path/"indi.sock"), "indi_simulator_ccd"],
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
            monkeypatch.setattr(local_indi, "selected", lambda *_: (backend, device, "camera", "connected"))
            camera = video.CameraROIController(1, 1)
            settings = video.RecordingRequest(server=1,camera=1,mode="planetary",target="jupiter",method="planet",
                                              exposure_ms=50, roi={"x":0,"y":0,"width":320,"height":240})
            try:
                roi = await camera.start(settings)
                output = tmp_path/"simulator.ser"
                writer = SerWriter(output, roi.width, roi.height, 8, None, camera.name)
                try:
                    for _ in range(4):
                        frame, stamp = await camera.frame(8)
                        assert frame.shape == (roi.height, roi.width)
                        writer.write(frame, stamp)
                finally:
                    writer.close()
                assert output.stat().st_size == 178 + 4*(320*240+8)
            finally:
                await camera.stop()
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
