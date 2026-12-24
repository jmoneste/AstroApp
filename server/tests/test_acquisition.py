import io
import json
import time

import numpy as np
import pytest
from astropy.io import fits
from fastapi.testclient import TestClient
from PIL import Image

from astroapp import local_indi
from astroapp.database import connection, migrate
from astroapp.main import app
from astroapp.security import initialize_admin


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "astroapp.sqlite3"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    monkeypatch.setenv("ASTROAPP_MIN_FREE_GB", "0")
    return tmp_path


def authenticate(client):
    initialize_admin("integration-test-password")
    assert client.post("/api/login", json={"password": "integration-test-password"}).status_code == 200


def wait_for_job(client, ident):
    for _ in range(80):
        job = next(row for row in client.get("/api/acquisition").json() if row["id"] == ident)
        if job["state"] in {"COMPLETED", "FAILED", "ABORTED"}:
            return job
        time.sleep(.1)
    pytest.fail("Acquisition did not reach a terminal state")


def test_capture_through_local_indi_simulator(state_dir,monkeypatch):
    import os
    if os.getenv("ASTROAPP_TEST_INDI_SIMULATOR") != "1":
        pytest.skip("Start the INDI CCD simulator on loopback and opt in")
    with TestClient(app) as client:
        authenticate(client)
        server=client.get("/api/servers").json()[0]["id"]
        endpoint=f"/api/servers/{server}/devices"
        for _ in range(40):
            reply=client.get(endpoint)
            if reply.status_code==200 and any(item["DeviceName"]=="CCD Simulator" for item in reply.json()["devices"]):
                break
            time.sleep(.1)
        camera=next(item for item in reply.json()["devices"]
                    if item["DeviceName"]=="CCD Simulator" and item["DeviceType"]=="camera")
        path=f"{endpoint}/camera/{camera['DeviceNumber']}"
        try:
            assert client.put(path+"/connection",json={"connected":True}).status_code==200
            submitted=client.post("/api/acquisition",json={"server_id":server,"camera":camera["DeviceNumber"],
                "target":"INDI simulator", "groups":[{"seconds":.1}]})
            assert submitted.status_code==201,submitted.text
            result=wait_for_job(client,submitted.json()["id"])
            assert result["state"]=="COMPLETED",result
            frame=client.get("/api/images").json()[0]
            data=client.get(f"/api/images/{frame['job_id']}/{frame['sequence']}/fits")
            with fits.open(io.BytesIO(data.content)) as hdus:
                assert hdus[0].data.ndim==2
                assert hdus[0].data.dtype==np.uint16
            submitted=client.post("/api/acquisition",json={"server_id":server,"camera":camera["DeviceNumber"],
                "target":"INDI simulator flats", "groups":[{"seconds":.05,"frame":"Flat","auto_flat":True}]})
            assert submitted.status_code==201,submitted.text
            ident=submitted.json()["id"]
            prompts=[]
            for _ in range(450):
                result=next(j for j in client.get("/api/acquisition").json() if j["id"]==ident)
                if result["state"] in ("COMPLETED","FAILED"):
                    break
                if result["state"] in ("WAITING_COVER","WAITING_LIGHT"):
                    if not prompts or result["detail"]!=prompts[-1]:
                        prompts.append(result["detail"])
                        assert client.post(f"/api/acquisition/{ident}/covered").is_success
                time.sleep(.1)
            assert result["state"]=="COMPLETED",result
            assert prompts and "cover" in prompts[-1].lower()
            frames=[i["metadata"] for i in client.get("/api/images").json() if i["job_id"]==ident]
            assert {m["IMAGETYP"] for m in frames}=={"Flat","Dark flat"}
            assert frames[0]["EXPTIME"]==frames[1]["EXPTIME"]
            flat=next(m for m in frames if m["IMAGETYP"]=="Flat")
            assert flat["FLATMEAN"]==pytest.approx(flat["FLATTGT"],rel=.10)
            assert flat["EXPTIME"]!=.05
            settings=f"/api/acquisition/flat-settings/{server}/{camera['DeviceNumber']}"
            assert client.put(settings,json={"target_percent":40}).is_success
            assert client.get(settings).json()["target_percent"]==40
        finally:
            client.put(path+"/connection",json={"connected":False})


def test_restart_reconciles_active_jobs_without_starting_hardware(state_dir):
    migrate()
    with connection() as db:
        db.execute("UPDATE servers SET name='Fixture' WHERE id=1")
        plan = json.dumps({"groups": [{"count": 1}]})
        db.execute("INSERT INTO acquisition_jobs VALUES('old',1,0,'fixture','M 42',?,0,'EXPOSING',NULL,5,0)", (plan,))
        db.execute("INSERT INTO acquisition_jobs VALUES('future',1,0,'fixture','M 42',?,?,'SCHEDULED',NULL,NULL,0)",
                   (plan, time.time() + 3600))
    with TestClient(app) as client:
        authenticate(client)
        jobs = {row["id"]: row for row in client.get("/api/acquisition").json()}
        assert jobs["old"]["state"] == "PAUSED"
        assert jobs["old"]["exposure_ends"] is None
        assert jobs["future"]["state"] == "SCHEDULED"
        assert client.post("/api/acquisition/future/cancel").json()["state"] == "ABORTED"


def test_mosaic_plan_slews_solves_and_stores_each_panel(state_dir, monkeypatch):
    from astroapp import mount_workflows as motion
    events=[]
    solution_ra = 0

    async def fake_devices(url):
        return [{"DeviceType":"camera","DeviceNumber":0,"UniqueID":"test-camera"},
                {"DeviceType":"telescope","DeviceNumber":0,"UniqueID":"test-mount"}]

    async def fake_get(url,path,**parameters):
        member=path.rsplit("/",1)[-1]
        if "/telescope/" in path:
            return {"connected":True,"atpark":False,"slewing":False,"tracking":True,"canslewasync":True,
                    "alignmentmode":2,"equatorialsystem":2,"sideofpier":0,"destinationsideofpier":0,
                    "rightascension":solution_ra/15,"declination":45}[member]
        return {"connected":True,"camerastate":0,"canabortexposure":True,"cfapattern":None,"exposuremin":.001,
                "exposuremax":10,"cansetccdtemperature":False,"canswitchcooler":False,"numx":2,"numy":3,"maxadu":65535,"name":"Fixture Cam","imageready":True,
                "gain":0,"offset":0,"ccdtemperature":0,"binx":1,"biny":1,"pixelsizex":4,"pixelsizey":4}[member]

    async def fake_put(url,path,**parameters):
        nonlocal solution_ra
        assert not path.endswith(("/setccdtemperature", "/cooleron"))
        if path.endswith("/slewtocoordinatesasync"):
            solution_ra = parameters["RightAscension"]*15
            events.append("slew")
        if path.endswith("/startexposure"):
            events.append("expose")

    async def fake_image(*args):
        return np.ones((3,2),dtype=np.uint16)

    async def fake_solve(source,data):
        events.append("solve")
        return {"ra_icrs_deg":solution_ra,"dec_icrs_deg":45}

    from astroapp import astronomy
    monkeypatch.setattr(local_indi,"get",fake_get)
    monkeypatch.setattr(local_indi,"devices",fake_devices)
    monkeypatch.setattr(local_indi,"put",fake_put)
    monkeypatch.setattr(local_indi,"camera_image",fake_image)
    monkeypatch.setattr(astronomy,"solve_path",fake_solve)
    import shutil
    original_which=shutil.which
    monkeypatch.setattr(shutil,"which",lambda name: "/test/solve-field" if name=="solve-field" else original_which(name))
    with TestClient(app) as client:
        authenticate(client)
        server=client.get("/api/servers").json()[0]["id"]
        response=client.post("/api/acquisition",json={"server_id":server,"camera":0,"target":"Test mosaic",
            "mount":{"server_id":server,"number":0,"latitude":10,"longitude":-84,"elevation":0,
                     "minimum_altitude":20,"maximum_hour_angle":4,"clearance_confirmed":True,"solve_exposure":.05},
            "pointings":[{"ra":30,"dec":45},{"ra":40,"dec":45}],"groups":[{"seconds":.1,"temperature":-10}],"pre_tasks":{"cooler_on":True}})
        assert response.status_code==201,response.text
        job=wait_for_job(client,response.json()["id"])
        assert job["state"]=="COMPLETED",job
        assert job["completed"]==job["total"]==2
        assert events==["slew","expose","solve","expose"]*2
        frames=client.get("/api/images?camera=fixturecam&target=mosaic").json()
        assert {frame["metadata"]["PANEL"] for frame in frames}=={1,2}
        assert all("SET-TEMP" not in frame["metadata"] for frame in frames)
        assert client.get("/api/images/cameras").json()==["Fixture Cam"]
        assert client.get("/api/images?camera=other").json()==[]


def test_accessory_positions_are_bounded_and_verified(state_dir, monkeypatch):
    register = {"focuser":100, "filterwheel":0}
    writes=[]
    async def get(url,path):
        _,kind,_,member=path.rsplit("/",3)
        return {"connected":True,"absolute":True,"ismoving":False,"maxstep":1000,
                "maxincrement":50,"position":register[kind],"names":["L","R"]}[member]
    async def put(url,path,**params):
        _,kind,_,member=path.rsplit("/",3)
        register[kind]=params["Position"]
        writes.append(member)
    monkeypatch.setattr(local_indi,"get",get)
    monkeypatch.setattr(local_indi,"put",put)
    with TestClient(app) as client:
        authenticate(client)
        server=client.get("/api/servers").json()[0]["id"]
        focuser=f"/api/servers/{server}/devices/focuser/0/position"
        wheel=f"/api/servers/{server}/devices/filterwheel/0/position"
        assert client.put(focuser,json={"position":200}).status_code==422
        assert client.put(focuser,json={"position":125}).json()=={"position":125,"stopped":False}
        assert client.put(wheel,json={"position":2}).status_code==502
        assert client.put(wheel,json={"position":1}).json()=={"position":1}
        assert writes==["move","position"]




def test_storage_history_and_activity_removal(state_dir):
    original = state_dir / "images"
    newer = original / "second"
    newer.mkdir(parents=True)
    (original / "old.fits").write_bytes(b"old")
    (newer / "new.fits").write_bytes(b"new")
    with TestClient(app) as client:
        authenticate(client)
        assert client.put("/api/storage", json={"root": str(newer)}).json()["root"] == str(newer)
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('history',1,0,'fixture','Test',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups": [{"count": 2}]}),))
            for sequence, name in enumerate(("old", "new"), 1):
                db.execute("INSERT INTO exposure_records VALUES('history',?,?,?,'{}',0)",
                           (sequence, f"{name}.fits", f"{name}.jpg"))
            db.execute("INSERT INTO exposure_storage VALUES('history',2,?)", (str(newer),))
        assert client.get("/api/images/history/1/fits").content == b"old"
        assert client.get("/api/images/history/2/fits").content == b"new"
        assert client.delete("/api/acquisition/history").is_success
        assert client.get("/api/acquisition").json() == []
        assert client.get("/api/images/history/2/fits").content == b"new"


def test_visible_catalog_with_offline_ephemeris(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO celestial_catalogs VALUES(4242,'fixture','fixture')")
            db.execute("""INSERT INTO celestial_objects(catalog_id,name,aliases,ra,dec,object_type)
                          VALUES(4242,'North test','test alias',0,89,'Star')""")
        response = client.post("/api/astronomy/visible-targets",json={
            "start":"2026-12-08T04:00:00Z","latitude":45,"longitude":-84,"name":"test alias","min_altitude":20})
        assert response.is_success, response.text
        assert response.json()["targets"][0]["name"] == "North test"


def test_offset_from_capped_fits(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        (state_dir / "images").mkdir()
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('offset',1,0,'fixture','Offset calibration',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups": [{"count": 4}]}),))
            for sequence, offset in enumerate((0, 0, 5, 5), 1):
                filename = f"offset{sequence}.fits"
                fits.writeto(state_dir / "images" / filename, np.full((96, 96), offset, dtype=np.uint16))
                db.execute("INSERT INTO exposure_records VALUES('offset',?,?,?,?,0)",
                           (sequence, filename, f"{sequence}.jpg", json.dumps({"OFFSET":offset})))
        response = client.get("/api/acquisition/offset/offset-estimate")
        assert response.is_success, response.text
        assert response.json()["offset"] == 5


def test_exposure_estimated_from_local_calibration(state_dir):
    rng = np.random.default_rng(194)
    camera = {"INSTRUME":"Fixture camera", "CAMUID":"fixture", "GAIN":100, "OFFSET":10, "MAXADU":65535,
              "XBINNING":1, "YBINNING":1}
    with TestClient(app) as client:
        authenticate(client)
        (state_dir / "images").mkdir()
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('cal',1,0,'fixture','Calibration',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups": [{"count": 6}]}),))
            frames = (("Bias", .01, 500, 5), ("Bias", .01, 500, 5),
                      ("Flat", 2, 20500, 100), ("Flat", 2, 20500, 100),
                      ("Dark", 30, 520, 5), ("Light", 30, 670, 10))
            for sequence, (frame, duration, level, noise) in enumerate(frames, 1):
                filename = f"cal{sequence}.fits"
                data = rng.normal(level, noise, (256,256)).astype(np.uint16)
                fits.writeto(state_dir / "images" / filename, data)
                db.execute("INSERT INTO exposure_records VALUES('cal',?,?,?,?,0)",
                           (sequence, filename, f"{sequence}.jpg", json.dumps({**camera,"EXPTIME":duration,"IMAGETYP":frame})))
            db.execute("""INSERT INTO image_quality VALUES('cal',6,'{"background_adu":670,"saturated_percent":0}')""")
        response = client.get("/api/images/cal/6/exposure-estimate")
        assert response.is_success, response.text
        result = response.json()
        assert result["conversion_gain_e_per_adu"] == pytest.approx(2, rel=.05)
        assert result["sky_electrons_per_pixel_second"] == pytest.approx(10, rel=.05)
        assert result["read_noise_threshold_seconds"] == pytest.approx(100, rel=.1)


def test_gallery_reconciles_disk_and_can_delete_image(state_dir):
    image_dir = state_dir / "images"
    preview_dir = state_dir / "previews"
    image_dir.mkdir()
    preview_dir.mkdir()
    (image_dir / "present.fits").write_bytes(b"fits")
    (preview_dir / "present.jpg").write_bytes(b"jpeg")
    (preview_dir / "missing.jpg").write_bytes(b"stale jpeg")
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('gallery',1,0,'fixture','Gallery',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups": [{"count": 2}]}),))
            for seq, name in enumerate(("present", "missing"), 1):
                db.execute("INSERT INTO exposure_records VALUES('gallery',?,?,?,?,0)", (
                    seq, f"{name}.fits", f"{name}.jpg", json.dumps({"INSTRUME":name,"DATE-OBS":"2026-01-01T00:00:00"})))
                db.execute("INSERT INTO plate_solutions VALUES('gallery',?,'{}')", (seq,))
        assert [frame["sequence"] for frame in client.get("/api/images").json()] == [1]
        assert client.get("/api/images/cameras").json() == ["present"]
        assert client.get("/api/images/gallery/2/jpeg").status_code == 404
        assert [solution["sequence"] for solution in client.get("/api/astronomy/solutions").json()] == [1]
        assert client.delete("/api/images/gallery/1").status_code == 204
        assert not (image_dir / "present.fits").exists()
        assert not (preview_dir / "present.jpg").exists()
        assert client.get("/api/images/gallery/1/fits").status_code == 404
        assert client.get("/api/images").json() == []


def test_goto_route_uses_guarded_mount_without_physical_commands(state_dir, monkeypatch):
    from astroapp import mount_workflows as motion

    called = []
    async def fake_identity(*args):
        return "fixture-mount"
    class FakeMount:
        def __init__(self, url, config):
            self.config = config
        async def check_target_altitude(self,target):
            assert target.ra.deg>=0
        async def preflight(self):
            assert self.config.identity == "fixture-mount"
            called.append("preflight")
        async def slew(self, target, stop):
            assert not stop.is_set()
            called.append(round(target.ra.deg))
        async def current(self):
            return 2, 45
    monkeypatch.setattr(motion, "Mount", FakeMount)
    monkeypatch.setattr(motion, "identity", fake_identity)
    point = {"mount": {"server_id":1,"number":0,"latitude":10,"longitude":-84,"elevation":0,"minimum_altitude":20,"maximum_hour_angle":4,"clearance_confirmed":True},
             "target":{"ra":30,"dec":45}}
    with TestClient(app) as client:
        authenticate(client)
        response = client.put("/api/acquisition/mount/goto", json=point)
        assert response.status_code == 200, response.text
        assert called == ["preflight",30]
        assert response.json() == {"ra_hours":2,"dec_degrees":45}


def test_single_light_exposure_recommendation(state_dir):
    root = state_dir / "images"
    root.mkdir()
    data = np.full((64, 64), 1000, dtype=np.uint16)
    data[::5] = 65000
    header = fits.Header({"IMAGETYP":"Light","EXPTIME":30,"MAXADU":65535})
    fits.writeto(root / "single.fits", data, header)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('single',1,0,'fixture','Exposure',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups": [{"count": 1}]}),))
            db.execute("INSERT INTO exposure_records VALUES('single',1,'single.fits','single.jpg','{}',0)")
        response = client.get("/api/images/single/1/single-frame-exposure")
        assert response.is_success, response.text
        assert 0 < response.json()["suggested_seconds"] < 30
        assert response.json()["limit"] == "highlight headroom"


def test_cohort_launch_and_scheduled_removal(state_dir, monkeypatch):
    from astroapp import acquisition
    async def identity(url, number):
        return f"test-camera-{number}"
    monkeypatch.setattr(acquisition, "camera_identity", identity)
    plans = [{"server_id":1,"camera":n,"target":"Orion","groups":[{"seconds":30}],
              "start":"2099-01-01T00:00:00Z","acknowledge_unmonitored_schedule":True} for n in (1,2,3)]
    with TestClient(app) as client:
        authenticate(client)
        reply = client.post("/api/acquisition/parallel", json={"plans":plans})
        assert reply.status_code == 201, reply.text
        ids = reply.json()["ids"]
        with connection() as db:
            rows = db.execute("SELECT plan, scheduled_at FROM acquisition_jobs").fetchall()
        assert len({row["scheduled_at"] for row in rows}) == 1
        assert len({json.loads(row["plan"])["cohort"] for row in rows}) == 1
        assert client.delete("/api/acquisition/" + ids[0]).status_code == 204
        assert {job["state"] for job in client.get("/api/acquisition").json()} == {"ABORTED"}


@pytest.mark.parametrize("guided", [False, True])
def test_parallel_cameras_prepare_before_any_trigger(state_dir, monkeypatch, guided):
    import asyncio
    from types import SimpleNamespace
    from astroapp import acquisition, guiding
    commands = []
    if guided:
        settings = guiding.GuideProfile(name="test", camera=4, mount=5, focal_length=200, dither_enabled=True,
                                        dither_every=1, dither_pixels=3, dither_ra_only=True)

        async def profile(*_):
            return 1, settings

        async def settle(stop):
            if commands and commands[-1][1] == "dither":
                await asyncio.sleep(.025)
                commands.append(("mount", "settled"))

        async def wait_for_tracking(stop):
            pass

        def dither(distance, ra_only):
            assert (distance, ra_only) == (3, True)
            commands.append(("mount", "dither"))

        monkeypatch.setattr(acquisition, "plan_guider", profile)
        monkeypatch.setattr(guiding, "dither", dither)
        async def stop_capture():
            pass

        monkeypatch.setattr(guiding, "guider", SimpleNamespace(alive=True, camera=4, ident=1, settle=settle, wait_for_tracking=wait_for_tracking,
                                                              stop_capture=stop_capture,tracking_only=False))
    async def devices(url):
        return [{"DeviceType":"camera","DeviceNumber":n,"UniqueID":f"test-{n}"} for n in (1,2,3)]

    async def read(url, path, **_):
        return {"connected":True,"camerastate":0,"canabortexposure":True,"cfapattern":None,"exposuremin":.001,
                "exposuremax":10,"numx":2,"numy":3,"maxadu":65535,"name":"Fixture Cam","imageready":True,
                "gain":0,"offset":0,"ccdtemperature":0,"binx":1,"biny":1,"pixelsizex":4,"pixelsizey":4}[path.split("/")[-1]]

    async def write(url, path, **_):
        number, action = path.split("/")[-2:]
        if action == "prepareexposure":
            await asyncio.sleep(.01 * int(number))
        commands.append((number,action))

    async def image(url, path, *_):
        if guided:
            number = path.split("/")[-2]
            await asyncio.sleep(.025 * int(number))
            commands.append((number, "download"))
        return np.ones((3,2),dtype=np.uint16)

    monkeypatch.setattr(local_indi,"devices",devices)
    monkeypatch.setattr(local_indi,"get",read)
    monkeypatch.setattr(local_indi,"put",write)
    monkeypatch.setattr(local_indi,"camera_image",image)
    with TestClient(app) as client:
        authenticate(client)
        reply = client.post("/api/acquisition/parallel",json={"plans":[
            {"server_id":1,"camera":n,"target":"Fixture","groups":[{"seconds":.1,"count":2 if guided else 1}],
             **({"pre_tasks":{"guide_camera":4,"guide_mount":5}} if guided else {})} for n in (1,2,3)
        ]})
        assert reply.status_code == 201, reply.text
        for job in reply.json()["ids"]:
            assert wait_for_job(client,job)["state"] == "COMPLETED"
        sequence = ["prepareexposure"]*3 + ["triggerexposure"]*3
        assert [command for _,command in commands] == (
            sequence + ["download"]*3 + ["dither", "settled"] + sequence + ["download"]*3 if guided else sequence
        )
        assert {frame["camera"] for frame in client.get("/api/images").json()} == {1,2,3}


def test_offline_catalog_coverage_and_cached_survey(state_dir):
    import hashlib
    params = {"hips":"CDS/P/DSS2/color","width":768,"height":768,"fov":2.0,
              "ra":60.0,"dec":-35.0,"projection":"TAN","coordsys":"icrs","format":"jpg"}
    key = hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest()
    cache = state_dir / "survey-cache"
    cache.mkdir()
    (cache / f"{key}.jpg").write_bytes(b"\xff\xd8offline")
    with TestClient(app) as client:
        authenticate(client)
        coverage = next(row for row in client.get("/api/catalog/coverage").json() if row["name"]=="OpenNGC")
        assert coverage["north"] > 1000 and coverage["south"] > 1000
        assert coverage["objects"] == coverage["north"] + coverage["south"]
        response = client.get("/api/astronomy/survey?ra=60&dec=-35&fov=2")
        assert response.headers["X-AstroApp-Survey"] == "cached"
        assert response.content == b"\xff\xd8offline"


def test_cooling_setpoint_survives_requests_without_resending(state_dir, monkeypatch):
    writes = []

    async def read(url, path, **_):
        return {"connected":True,"cansetccdtemperature":True,"coolerpower":43,"cooleron":True,"canswitchcooler":True}.get(path.split("/")[-1])

    async def write(url, path, **values):
        writes.append((path.split("/")[-1], values))

    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(1,'Cooling fixture','camera')")
        url = "/api/servers/1/devices/camera/1"
        assert client.get(url).json()["readings"]["coolingsetpoint"]["value"] is None
        assert client.put(url+"/cooling", json={"enabled":True,"temperature":-10}).is_success
        for _ in range(2):
            data = client.get(url).json()["readings"]
            assert data["coolingsetpoint"]["value"] == -10
            assert data["coolerpower"]["value"] == 43
        assert writes == [("setccdtemperature", {"SetCCDTemperature":-10})]
        assert client.put(url+"/cooling", json={"enabled":False}).is_success
        assert client.get(url).json()["readings"]["coolingsetpoint"]["value"] == -10


def test_profile_connections_and_preview_do_not_archive(state_dir, monkeypatch):
    from astroapp import acquisition
    connected = set()
    async def devices(url, **kwargs):
        return [{"DeviceType":"camera","DeviceNumber":1,"UniqueID":"fixture-main","DeviceName":"Fixture Cam"}]
    async def read(url,path,**_):
        member=path.split("/")[-1]
        return {"connected":1 in connected,"camerastate":0,"canabortexposure":True,"cfapattern":None,
                "exposuremin":.001,"exposuremax":10,"numx":8,"numy":8,"maxadu":65535,"name":"Fixture Cam","imageready":True,
                "gain":0,"offset":0,"ccdtemperature":0,"binx":1,"biny":1,"pixelsizex":4,"pixelsizey":4}[member]
    async def write(url,path,**params):
        if path.endswith("/connected"):
            connected.add(1)
    async def image(*_):
        return np.arange(64,dtype=np.uint16).reshape(8,8)
    monkeypatch.setattr(local_indi,"devices",devices)
    monkeypatch.setattr(local_indi,"refresh_devices",devices)
    monkeypatch.setattr(local_indi,"present_devices",devices)
    monkeypatch.setattr(local_indi,"get",read)
    monkeypatch.setattr(local_indi,"put",write)
    monkeypatch.setattr(local_indi,"camera_image",image)
    monkeypatch.setattr(acquisition.coordinator,"quick_frames",{})
    with TestClient(app) as client:
        authenticate(client)
        profile={"name":"Home","slots":{"main":1},"location":{"latitude":10,"longitude":-84},"minimum_altitude":30}
        assert client.post("/api/profiles",json={**profile,"location":None}).status_code == 422
        assert client.post("/api/profiles",json=profile).status_code == 201
        assert client.get("/api/profiles").json()[0]["minimum_altitude"] == 30
        with connection() as db:
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(2,'Fixture Mount','telescope')")
        assert client.post("/api/profiles/connect",json={"slots":{"main":1,"mount":2}}).json() == {
            "errors":{"mount":"Fixture Mount is offline. Attach it and refresh local devices."},
            "disconnected":{"mount":"Fixture Mount is offline. Attach it and refresh local devices."}}
        payload={"server_id":1,"camera":1,"target":"Fixture","groups":[{"seconds":.1}],"preview":True}
        response=client.post("/api/acquisition",json=payload)
        assert response.status_code == 201, response.text
        job=response.json()["id"]
        assert wait_for_job(client,job)["state"] == "COMPLETED"
        assert not (state_dir/"images").exists()
        assert client.get("/api/images").json() == []
        assert client.get(f"/api/quick-preview/{job}/1/jpeg").content.startswith(b"\xff\xd8")
        assert client.put("/api/storage/filenames",json={"filter":True,"manual_filter":"H-alpha","gain":True}).is_success
        response=client.post("/api/acquisition",json={**payload,"preview":False,"sky_angle":42})
        assert response.status_code == 201, response.text
        saved=response.json()["id"]
        assert wait_for_job(client,saved)["state"] == "COMPLETED"
        image=client.get(f"/api/images/{saved}/1/fits")
        header = fits.getheader(io.BytesIO(image.content))
        assert header["SKYPA"] == 42
        assert header["FILTER"] == "H-alpha"
        with connection() as db:
            file_path = db.execute("SELECT fits_path FROM exposure_records WHERE job_id=?", (saved,)).fetchone()[0]
        assert "_H-alpha_Gain0_" in file_path


def test_polar_correction_uses_in_memory_preview_and_reference_camera(state_dir,monkeypatch):
    from astroapp import acquisition, polar_refinement
    timestamp="2026-12-08T05:00:00"
    quick={"camera":1,"server_id":1,"metadata":{"DATE-OBS":timestamp,"EXPTIME":2}}
    monkeypatch.setattr(acquisition.coordinator,"quick_frames",{(1,1):(quick|{"job_id":"polar-preview"},b"jpeg",None)})

    async def solve(job, target):
        assert job=="polar-preview" and target.ra==80
        return {"ra_icrs_deg":80,"dec_icrs_deg":30,"positive_y_angle_at_center_deg_east_of_north":65,"parity":"positive"}

    monkeypatch.setattr(polar_refinement,"solve_quick_preview",solve)
    body={"latitude":10,"longitude":-84,"elevation":0,"axis_altitude_deg":10,"axis_azimuth_deg":0,
          "camera":1,"server_id":1,"reference":{"ra":80,"dec":30,"angle":65,"parity":"positive",
          "observed_at":"2026-12-08T05:00:01Z"}}
    with TestClient(app) as client:
        authenticate(client)
        response=client.post("/api/acquisition/preview/polar-preview/polar-correction",json=body)
        assert response.is_success,response.text
        assert response.json()["total_error_arcmin"]==pytest.approx(0,abs=1e-5)
        assert client.post("/api/acquisition/preview/polar-preview/polar-correction",json=body|{"camera":2}).status_code==422


def test_connect_all_refreshes_and_assigns_single_camera(state_dir,monkeypatch):
    from astroapp import local_indi
    events=[]
    state={}

    async def discover(url, *, only=None):
        events.append("discover")
        return [{"DeviceType":"camera","DeviceNumber":1,"DeviceName":"USB camera"}]

    async def read(url,path):
        return state.get(path,False)

    async def write(url,path,**params):
        events.append(path)
        state[path]=params["Connected"]

    monkeypatch.setattr(local_indi,"refresh_devices",discover)
    monkeypatch.setattr(local_indi,"get",read)
    monkeypatch.setattr(local_indi,"put",write)
    with TestClient(app) as client:
        authenticate(client)
        response=client.post("/api/profiles/connect",json={"slots":{},"discover_all":True})
        assert response.json()=={"errors":{},"verified":1,"slots":{"main":1}}
        assert events==["discover","/devices/camera/1/connected"]


def test_survey_source_selects_nina_or_dss_cache(state_dir,monkeypatch):
    import hashlib
    from astroapp import nina_cache
    calls=[]
    def render(*_):
        calls.append("offline")
        return b"nina"
    monkeypatch.setattr(nina_cache,"render",render)
    params={"hips":"CDS/P/DSS2/color","width":768,"height":768,"fov":2.0,"ra":60.0,
            "dec":-35.0,"projection":"TAN","coordsys":"icrs","format":"jpg"}
    key=hashlib.sha256(json.dumps(params,sort_keys=True).encode()).hexdigest()
    cache=state_dir/"survey-cache"
    cache.mkdir()
    (cache/f"{key}.jpg").write_bytes(b"dss")
    with TestClient(app) as client:
        authenticate(client)
        survey="/api/astronomy/survey?ra=60&dec=-35&fov=2"
        assert client.get(survey+"&source=dss").content==b"dss"
        assert calls==[]
        assert client.get(survey+"&source=offline").content==b"nina"
        assert calls==["offline"]


def test_framing_center_endpoint_uses_each_requested_center(state_dir,monkeypatch):
    from astroapp import acquisition,mount_workflows as motion
    import shutil
    calls=[]

    class Mount:
        def __init__(self,url,config):
            self.config=config
        async def check_target_altitude(self,target):
            assert target.ra.deg>=0
        async def preflight(self):
            assert self.config.identity=="mount-id"
        async def current(self):
            return 2,40

    async def identity(*args):
        return "mount-id"

    async def get(url,path):
        return True if path.endswith("/connected") else 0

    async def center(camera,mount,target,stop,update):
        assert camera.number==7 and not stop.is_set()
        calls.append((target.ra,target.dec))

    monkeypatch.setattr(motion,"Mount",Mount)
    monkeypatch.setattr(motion,"identity",identity)
    monkeypatch.setattr(motion,"center",center)
    monkeypatch.setattr(local_indi,"get",get)
    monkeypatch.setattr(shutil,"which",lambda program:"/test/solve-field")
    with TestClient(app) as client:
        authenticate(client)
        mount={"server_id":1,"number":2,"latitude":10,"longitude":-84,"elevation":0,
               "minimum_altitude":20,"maximum_hour_angle":4,"clearance_confirmed":True}
        for ra,dec in ((30,40),(30.2,39.9)):
            response=client.put("/api/acquisition/mount/center-frame",json={
                "mount":mount,"camera_server":1,"camera":7,"target":{"ra":ra,"dec":dec}})
            assert response.is_success,response.text
            assert acquisition.coordinator.mount_job is None
        assert calls==[(30,40),(30.2,39.9)]


@pytest.mark.parametrize("linked", [False, True])
def test_manual_hold_renews_and_stops_when_heartbeat_expires(monkeypatch, linked):
    import asyncio
    import time
    from astroapp import acquisition

    calls = []

    async def read(url, path):
        return {
            "connected": True,
            "canpark": True,
            "atpark": False,
            "slewing": False,
            "motioncontrols": {"directions": ["right"], "guide_rate": .5,
                               "guide_linked_slew_rates": ["SLEW_1X"] if linked else []},
        }[path.rsplit("/", 1)[-1]]

    async def write(url, path, **kwargs):
        calls.append((path.rsplit("/", 1)[-1], kwargs))

    async def idle():
        return True

    monkeypatch.setattr(acquisition, "server_url", lambda _: "test")
    monkeypatch.setattr(acquisition.local_indi, "get", read)
    monkeypatch.setattr(acquisition.local_indi, "put", write)
    monkeypatch.setattr(acquisition.motion, "require_idle_guider", idle)
    monkeypatch.setattr(acquisition, "coordinator", acquisition.Coordinator())

    async def exercise():
        command = acquisition.MountHoldCommand(direction="right", rate="SLEW_1X")
        first = await acquisition.start_mount_hold(1, 0, command)
        hold = acquisition.coordinator.manual_hold
        hold.deadline = time.monotonic() + .1
        assert await acquisition.update_mount_hold(first["id"], "keep") == {"active": True}
        assert hold.deadline > time.monotonic() + 1
        assert await acquisition.update_mount_hold(first["id"], "stop") == {"active": False}
        assert acquisition.coordinator.mount_job is None

        await acquisition.start_mount_hold(1, 0, command)
        hold = acquisition.coordinator.manual_hold
        hold.deadline = time.monotonic()
        await asyncio.wait_for(hold.task, 1)
        assert acquisition.coordinator.mount_job is None

    asyncio.run(exercise())
    expected = [
        ("manualrate", {"Rate": "SLEW_1X"}),
        ("manualmotion", {"Direction": "right", "Start": True}),
        ("manualmotion", {"Direction": "right", "Start": False}),
    ]
    if linked:
        expected.append(("guiderate", {"Rate": .5}))
    assert calls == expected * 2


def test_disconnect_all_deduplicates_driver_interfaces_and_reports_failures(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from astroapp import acquisition, local_indi, profiles

    connected = {"mount": True, "wheel": True, "camera": True}
    drivers = {1:"mount", 2:"mount", 3:"wheel", 4:"camera"}
    calls = []

    async def idle():
        return True

    async def devices(_):
        return [{"DeviceName": drivers[number], "DeviceType": kind, "DeviceNumber": number, "Connected": True}
                for number,kind in ((1,"telescope"),(2,"focuser"),(3,"filterwheel"),(4,"camera"))]

    def selected(url, path):
        return None, SimpleNamespace(devicename=drivers[int(path.split("/")[-2])]), None, None

    async def read(url, path):
        return connected[selected(url, path)[1].devicename]

    async def write(url, path, *, Connected):
        key = selected(url, path)[1].devicename
        calls.append(key)
        if key == "wheel":
            raise ValueError("Driver refused")
        connected[key] = Connected

    monkeypatch.setattr(acquisition, "coordinator", acquisition.Coordinator())
    monkeypatch.setattr(acquisition.motion, "require_idle_guider", idle)
    monkeypatch.setattr(local_indi, "devices", devices)
    monkeypatch.setattr(local_indi, "selected", selected)
    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    assert asyncio.run(profiles.disconnect_all()) == {"disconnected": 2, "errors": {"wheel":"Driver refused"}}
    assert calls == ["mount", "wheel", "camera"]


@pytest.mark.parametrize("mount_action", ["home", "park"])
def test_completion_tasks_order_and_cancel(monkeypatch, mount_action):
    import asyncio
    from types import SimpleNamespace

    from astroapp import acquisition, local_indi

    calls = []

    async def idle(stop):
        pass

    async def read(member, **kwargs):
        return member in {"connected", "canpark", "canswitchcooler"}

    async def move(url, path, **kwargs):
        assert path.endswith("/gohome")
        calls.append("home")

    async def park(url, path, stop):
        calls.append("park")

    async def cool(member, *, CoolerOn):
        assert member == "cooleron" and CoolerOn is False
        calls.append("cooler")

    async def disconnect(url):
        calls.append("disconnect")
        return {"disconnected":2, "errors":{}}

    monkeypatch.setattr(acquisition, "stop_guider", idle)
    monkeypatch.setattr(local_indi, "put", move)
    monkeypatch.setattr(acquisition, "park_mount", park)
    monkeypatch.setattr(local_indi, "disconnect_devices", disconnect)

    async def exercise():
        stop = asyncio.Event()
        tasks = acquisition.CompletionTasks(mount=mount_action, cooler_off=True, disconnect=True)
        mount = SimpleNamespace(url="local", path="/devices/telescope/1/", read=read)
        camera = SimpleNamespace(url="local", read=read, write=cool)
        completed = await acquisition.finish_plan(tasks, mount, camera, stop, lambda *args: None)
        assert completed[-1] == "2 devices disconnected"
        stop.set()
        with pytest.raises(acquisition.Cancelled):
            await acquisition.finish_plan(tasks, mount, camera, stop, lambda *args: None)

    asyncio.run(exercise())
    assert calls == [mount_action, "cooler", "disconnect"]


def test_setting_camera_temperature_while_off_stages_without_enabling(state_dir, monkeypatch):
    writes = []

    async def read(url, path, **kwargs):
        return {"connected":True,"cansetccdtemperature":True,"canswitchcooler":True,
                "cooleron":False}.get(path.split("/")[-1])

    async def write(url, path, **values):
        writes.append((path.split("/")[-1], values))

    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(1,'Cooling fixture','camera')")
        cooling = "/api/servers/1/devices/camera/1/cooling"
        assert client.put(cooling, json={"temperature":-10}).is_success
        assert writes == []
        assert client.put(cooling, json={"enabled":True}).is_success
        assert writes == [("cooleron", {"CoolerOn":True}), ("setccdtemperature", {"SetCCDTemperature":-10})]
        assert client.put(cooling, json={"enabled":False}).is_success
        assert writes[-1] == ("cooleron", {"CoolerOn":False})


def test_edit_profile_preserves_id_and_snapshots_only_assigned_devices(state_dir, monkeypatch):
    async def devices(url):
        return [{"DeviceType":"camera", "DeviceNumber":1, "DeviceName":"Camera", "Connected":True},
                {"DeviceType":"focuser", "DeviceNumber":2, "DeviceName":"Focuser", "Connected":True}]

    async def read(url, path):
        return {"gain":120, "offset":20, "binx":1, "biny":1, "cooleron":False, "position":2200}.get(path.split("/")[-1])

    monkeypatch.setattr(local_indi, "present_devices", devices)
    monkeypatch.setattr(local_indi, "get", read)
    payload = {"name":"Home","slots":{"main":1},"location":{"latitude":10,"longitude":-84},
               "minimum_altitude":30,"telescope_id":12,"centering":{"probe":4,"tolerance":20}}
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO equipment(id,category,model) VALUES(12,'Telescope','RedCat')")
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(1,'Camera','camera')")
        result = client.post("/api/profiles", json=payload)
        assert result.status_code == 201, result.text
        profile = result.json()
        assert "connected_devices" not in profile
        assert profile["device_settings"]["1"]["gain"] == 120
        assert "2" not in profile["device_settings"]
        new = client.put(f"/api/profiles/{profile['id']}", json={**payload,"name":"Remote","minimum_altitude":42})
        assert new.is_success, new.text
        assert [item["name"] for item in client.get("/api/profiles").json()] == ["Remote"]
        assert new.json()["id"] == profile["id"]
        assert new.json()["telescope_id"] == 12
        assert new.json()["centering"]["probe"] == 4
        assert client.get("/api/astronomy/location/saved").json()["longitude"] == -84


def test_planner_checks_guiding_before_queuing(state_dir, monkeypatch):
    from astroapp import acquisition

    async def not_configured(mount, guide_camera):
        assert (mount,guide_camera) == (2,3)
        raise ValueError("Guiding is not configured for this plan")

    monkeypatch.setattr(acquisition, "plan_guider", not_configured)
    with TestClient(app) as client:
        authenticate(client)
        response = client.post("/api/acquisition", json={
            "server_id":1, "camera":1, "target":"Test", "groups":[{"seconds":1}],
            "mount":{"server_id":1,"number":2,"latitude":10,"longitude":-84,"elevation":0},
            "pointings":[{"ra":30,"dec":45}],"workspace":"planner","pre_tasks":{"guide_camera":3},
        })
        assert response.status_code == 409
        assert "Guiding is not configured" in response.json()["detail"]
        assert not client.get("/api/acquisition").json()


@pytest.mark.parametrize("enough_space", [True, False])
def test_usb_export_moves_only_calibration_and_preserves_archive(state_dir, monkeypatch, enough_space):
    from astroapp import acquisition
    migrate()
    source, usb = state_dir/"images", state_dir/"usb"
    source.mkdir()
    usb.mkdir()
    monkeypatch.setattr(acquisition, "mounted_storage",
                        lambda: [{"id":"fixture","path":str(usb),"usb":True,"writable":True}])
    with connection() as db:
        db.execute("INSERT INTO acquisition_jobs VALUES('testusb',1,0,'device','Fixture',?,0,'COMPLETED',NULL,NULL,0)",
                   (json.dumps({"groups": [{"count":2}]}),))
        for sequence, frame in enumerate(("Dark","Light"), 1):
            name = f"{frame}.fits"
            (source/name).write_bytes(frame.encode())
            db.execute("INSERT INTO exposure_records VALUES(?,?,?,?,?,?)",
                       ("testusb",sequence,name,name+".jpg",json.dumps({"IMAGETYP":frame}),0))
            db.execute("INSERT INTO exposure_storage VALUES(?,?,?)",("testusb",sequence,str(source)))
    if not enough_space:
        from types import SimpleNamespace
        statvfs = acquisition.os.statvfs
        monkeypatch.setattr(acquisition.os, "statvfs", lambda path: SimpleNamespace(f_frsize=4096, f_bavail=0)
                            if path == usb else statvfs(path))
    with TestClient(app) as client:
        authenticate(client)
        path = "/api/acquisition/usb-export"
        result = client.post(path,json={"mount_id":"fixture","calibration_only":True})
        assert result.status_code == 202
        for _ in range(40):
            progress = client.get(path).json()
            if progress["state"] != "moving":
                break
            time.sleep(.025)
        assert progress["total_bytes"] == 4 and progress["total_files"] == 1
        if not enough_space:
            assert progress["state"] == "failed" and "Not enough space" in progress["errors"][0]
            assert progress["bytes_copied"] == 0
            assert (source/"Dark.fits").exists() and not list(usb.iterdir())
            return
        assert progress["state"] == "finished" and progress["moved"] == 1 and progress["bytes_copied"] == 4
        assert not progress["errors"]
        assert (usb/"Dark.fits").read_bytes() == b"Dark"
        assert not (source/"Dark.fits").exists()
        assert (source/"Light.fits").is_file()
        assert acquisition.saved_fits("testusb",1) == usb/"Dark.fits"


def test_annotated_fits_download_encodes_jpeg(state_dir):
    from astropy.wcs import WCS
    from astroapp.astronomy import annotated_image
    migrate()
    source=state_dir/"solution.fits"
    fits.writeto(source,np.arange(128*128,dtype=np.uint16).reshape(128,128))
    wcs=WCS(naxis=2)
    wcs.wcs.crval=[83.82,-5.39]
    wcs.wcs.crpix=[64.5,64.5]
    wcs.wcs.cdelt=[-.01,.01]
    wcs.wcs.ctype=["RA---TAN","DEC--TAN"]
    response=annotated_image(source,{"wcs":dict(wcs.to_header()),"ra_icrs_deg":83.82,"dec_icrs_deg":-5.39})
    with Image.open(io.BytesIO(response.body)) as image:
        assert image.format == "JPEG"
        assert image.size == (128,128)


def test_plate_upload_keeps_color_and_returns_catalog_objects(state_dir, monkeypatch):
    import base64
    from astropy.wcs import WCS
    from astroapp import astronomy

    wcs = WCS(naxis=2)
    wcs.wcs.crval = [83.82, -5.39]
    wcs.wcs.crpix = [100.5, 100.5]
    wcs.wcs.cdelt = [-.01, .01]
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]

    async def solve(source, options):
        assert fits.getdata(source).shape == (200, 200)
        return {"wcs": dict(wcs.to_header()), "scale_arcsec_per_pixel": [36, 36]}

    monkeypatch.setattr(astronomy, "solve_path", solve)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO celestial_catalogs(name,source) VALUES('Annotation test','fixture')")
            db.execute("""INSERT INTO celestial_objects(catalog_id,name,aliases,object_type,ra,dec,common_name)
                          VALUES((SELECT id FROM celestial_catalogs WHERE name='Annotation test'),
                                 'Test ID','','Nebula',83.82,-5.39,'Test name')""")
        payload = io.BytesIO()
        Image.new("RGB", (200, 200), (190, 70, 30)).save(payload, format="PNG")
        response = client.post("/api/astronomy/solve-upload", content=payload.getvalue(),
                               headers={"Content-Type": "application/octet-stream"})
        assert response.status_code == 200, response.text
        data = response.json()
        assert {"id":"Test ID","name":"Test name","ra":83.82,"dec":-5.39} in data["objects"]
        with Image.open(io.BytesIO(base64.b64decode(data["image"]))) as annotated:
            red, green, blue = annotated.getpixel((10, 180))
            assert red > green > blue


def test_save_offset_updates_the_measured_camera_inventory(state_dir, monkeypatch):
    from astroapp import acquisition, sensor_analysis
    migrate()

    async def camera_name(camera, member):
        assert camera.number == 9 and member == "name"
        return "PlayerOne CCD Poseidon-M PRO"

    async def apply_settings(server, camera, settings):
        assert (server, camera, settings.offset) == (1, 9, 25)

    monkeypatch.setattr(acquisition.Camera, "read", camera_name)
    monkeypatch.setattr(acquisition, "set_camera_settings", apply_settings)
    monkeypatch.setattr(sensor_analysis, "offset_estimate", lambda job: {"offset": 25})
    with connection() as db:
        for model in ("Poseidon C", "Poseidon-M Pro"):
            db.execute("INSERT INTO equipment(category,manufacturer,model,properties) VALUES(?,?,?,?)",
                       ("Main camera", "Player One", model, '{"gain":125}'))
        db.execute("INSERT INTO rig_profiles(name,configuration) VALUES(?,?)", ("Home", '{"slots":{"main":9}}'))
        db.execute("INSERT INTO acquisition_jobs VALUES('offset-test',1,9,'camera','Offset calibration','{}',0,'COMPLETED',NULL,NULL,0)")
    with TestClient(app) as client:
        authenticate(client)
        reply = client.post("/api/acquisition/offset-test/save-offset", json={"profile_id":1})
        assert reply.status_code == 200, reply.text
        inventory = {item["model"]:item for item in client.get("/api/equipment").json()}
        assert inventory["Poseidon-M Pro"]["properties"]["gain"] == 125
        assert inventory["Poseidon-M Pro"]["properties"]["offset"] == 25
        assert "offset" not in inventory["Poseidon C"]["properties"]
        assert reply.json()["equipment_id"] == inventory["Poseidon-M Pro"]["id"]
    with connection() as db:
        config = json.loads(db.execute("SELECT configuration FROM rig_profiles WHERE id=1").fetchone()[0])
        assert config["device_settings"]["9"]["offset"] == 25


def test_bulk_gallery_deletion_reports_partial_results(state_dir):
    from astroapp import acquisition
    migrate()
    root=state_dir/"images"
    root.mkdir()
    (root/"delete.fits").write_bytes(b"fixture")
    with connection() as db:
        db.execute("INSERT INTO acquisition_jobs VALUES('delete-set',1,0,'camera','Gallery','{}',0,'COMPLETED',NULL,NULL,0)")
        db.execute("INSERT INTO exposure_records VALUES('delete-set',1,'delete.fits','delete.jpg','{}',0)")
        db.execute("INSERT INTO exposure_storage VALUES('delete-set',1,?)",(str(root),))
    with TestClient(app) as client:
        authenticate(client)
        result=client.post("/api/acquisition/delete-images",json={"images":[
            {"job_id":"delete-set","sequence":1},{"job_id":"delete-set","sequence":1},{"job_id":"unknown","sequence":1}
        ]})
        assert result.status_code==200
        assert result.json()=={"deleted":[{"job_id":"delete-set","sequence":1}],
                               "failed":[{"job_id":"unknown","sequence":1,"reason":"Image record not found"}]}
        assert not (root/"delete.fits").exists()
        assert not client.get("/api/images").json()


@pytest.mark.parametrize("absolute_positions", [False, True])
def test_side_by_side_switches_filters_and_refocuses_once_before_next_light(state_dir,monkeypatch,absolute_positions):
    from astroapp import focus
    events = []
    selected_slot = 0

    async def devices(url):
        return [{"DeviceType":"camera","DeviceNumber":n,"UniqueID":f"camera-{n}"} for n in (1,2)]

    async def read(url,path,**kwargs):
        member=path.rsplit("/",1)[-1]
        return {"connected":True,"absolute":True,"names":["L","R"],"position":selected_slot,
                "camerastate":0,"canabortexposure":True,"cfapattern":None,"exposuremin":.001,"exposuremax":30,
                "numx":8,"numy":8,"maxadu":65535,"name":"Fixture","imageready":True,"gain":0,"offset":0,
                "ccdtemperature":0,"binx":1,"biny":1,"pixelsizex":4,"pixelsizey":4}[member]

    async def write(url,path,**params):
        nonlocal selected_slot
        if "/filterwheel/" in path:
            selected_slot=params["Position"]
            events.append(("filter",selected_slot))
        if path.endswith("/triggerexposure"):
            events.append(("exposure",selected_slot))

    async def image(*args):
        return np.ones((8,8),dtype=np.uint16)

    async def refocus(policy,camera,server,stop):
        assert camera.number==1
        events.append(("focus",selected_slot))
        return 1000

    monkeypatch.setattr(local_indi,"devices",devices)
    monkeypatch.setattr(local_indi,"get",read)
    monkeypatch.setattr(local_indi,"put",write)
    monkeypatch.setattr(local_indi,"camera_image",image)
    monkeypatch.setattr(focus,"automatic_refocus",refocus)
    if absolute_positions:
        from astroapp import filter_settings
        class Device:
            def __init__(self,*args): pass
            async def initialize(self): return 5000
            async def read(self,member,optional=False): return True
            async def move(self,position,stop): events.append(("position",position))
        monkeypatch.setattr(focus,"FocusDevice",Device)
        monkeypatch.setattr(filter_settings,"read",lambda wheel,names:[{"position":5000},{"position":4800}])
    with TestClient(app) as client:
        authenticate(client)
        common={"server_id":1,"target":"Fixture","filterwheel":3,
                "groups":[{"seconds":.1,"filter_slot":0},{"seconds":.1,"filter_slot":1}]}
        if absolute_positions:
            common.update(workspace="autorun",focus_focuser=4)
        result=client.post("/api/acquisition/parallel",json={"plans":[
            {**common,"camera":1,"refocus":{"camera":1,"focuser":4,"at_start":True,"after_filter":True}},
            {**common,"camera":2},
        ]})
        assert result.status_code==201,result.text
        for job in result.json()["ids"]:
            outcome=wait_for_job(client,job)
            assert outcome["state"]=="COMPLETED",outcome
        expected=[("focus",0),("exposure",0),("exposure",0),("filter",1),("focus",1),("exposure",1),("exposure",1)]
        if absolute_positions:
            expected.insert(4,("position",4800))
            expected.insert(0,("position",5000))
        assert events==expected
        assert sorted(row["metadata"]["FILTER"] for row in client.get("/api/images").json())==["L","L","R","R"]


def test_refocus_triggers_rebase_after_success():
    from astroapp.refocus import RefocusPolicy,RefocusProgress
    policy=RefocusPolicy(focuser=7,camera=9,at_start=True,after_flip=True,
                         after_filter=True,every_hours=1,temperature_change=2)
    progress=RefocusProgress(0)
    assert progress.reasons(policy,0,0,0,20)==["target start"]
    progress.note(1,0,0,20,True)
    assert progress.reasons(policy,3500,0,0,21)==[]
    progress.flip_pending=True
    assert progress.reasons(policy,3601,1,1,17)==[
        "target start","filter change","meridian flip","elapsed time","focuser temperature change"]
    progress.note(3602,1,1,17,True)
    assert progress.reasons(policy,3700,1,1,17)==[]


def test_mount_site_sync_converts_manual_local_time_to_utc(state_dir, monkeypatch):
    sent = []
    async def read(url,path):
        return path.endswith("/connected")
    async def write(url,path,**values):
        sent.append((path,values))
    monkeypatch.setattr(local_indi,"get",read)
    monkeypatch.setattr(local_indi,"put",write)
    with TestClient(app) as client:
        authenticate(client)
        response=client.put("/api/acquisition/mount/site/1/1",json={
            "latitude":10,"longitude":-84,"elevation":900,"timezone":"America/Costa_Rica",
            "local_time":"2026-12-10T14:00:00",
        })
        assert response.status_code==200,response.text
    assert sent==[("/devices/telescope/1/syncsite",{
        "latitude":10.0,"longitude":-84.0,"elevation":900.0,"utc":"2026-12-10T20:00:00","offset":-6.0,
    })]


def test_mount_timezone_choices_include_dst_and_fractional_offsets(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        def choices(dst):
            response=client.get("/api/acquisition/mount/timezones",params={"local_time":"2026-07-01T12:00","apply_dst":dst})
            assert response.status_code==200,response.text
            return {item["id"]:item["offset"] for item in response.json()}
        assert choices(True)["America/New_York"]=="GMT−04:00"
        assert choices(False)["America/New_York"]=="GMT−05:00"
        assert choices(False)["Asia/Kathmandu"]=="GMT+05:45"


def test_bulk_hide_finished_activity(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        states = ["COMPLETED", "FAILED", "ABORTED", "PAUSED", "SCHEDULED", "EXPOSING"]
        plan = json.dumps({"groups": [{"count": 1}]})
        with connection() as db:
            db.executemany(
                "INSERT INTO acquisition_jobs VALUES(?,1,0,'fixture','Test',?,0,?,NULL,NULL,0)",
                [(state, plan, state) for state in states],
            )
            db.execute("INSERT INTO exposure_records VALUES('COMPLETED',1,'test.fits','test.jpg','{}',0)")
        for _ in range(2):
            assert client.delete("/api/acquisition/finished").status_code == 204
        assert {row["state"] for row in client.get("/api/acquisition").json()} == {
            "PAUSED", "SCHEDULED", "EXPOSING",
        }
        with connection() as db:
            assert db.execute("SELECT fits_path FROM exposure_records WHERE job_id='COMPLETED'").fetchone() is not None


def test_side_by_side_waits_for_ready_cameras_and_can_cancel():
    import asyncio
    from types import SimpleNamespace
    from astroapp.acquisition import Cancelled, Coordinator

    async def run():
        coordinator = Coordinator()
        plan = SimpleNamespace(cohort="batch", cohort_size=3, camera=1)
        stop = asyncio.Event()
        early = [asyncio.create_task(coordinator.wait_camera_group(plan, 1, "exposure", stop))
                 for _ in range(2)]
        await asyncio.sleep(0.01)
        assert all(not task.done() for task in early)
        last = asyncio.create_task(coordinator.wait_camera_group(plan, 1, "exposure", stop))
        assert sum(await asyncio.wait_for(asyncio.gather(*early, last), 1)) == 1
        waiting = asyncio.create_task(coordinator.wait_camera_group(plan, 2, "exposure", stop))
        stop.set()
        with pytest.raises(Cancelled):
            await asyncio.wait_for(waiting, 1)

    asyncio.run(run())


def test_support_trace_collects_events_and_stops(state_dir):
    from astroapp import diagnostic_trace

    with TestClient(app) as client:
        authenticate(client)
        path = "/api/diagnostics/trace"
        assert client.post(path).json()["started_at"]
        diagnostic_trace.record("acquisition", "camera-ready", camera=1, phase="exposure")
        assert client.get("/api/acquisition").is_success
        response = client.post(path + "/collect")
        assert response.status_code == 200
        assert response.json()["stopped_at"]
        assert any(event["event"] == "camera-ready" for event in response.json()["events"])
        diagnostic_trace.record("acquisition", "state", state="EXPOSING")
        assert client.get(path).json() == {"started_at": None, "events": 0}


@pytest.mark.parametrize("model,red,green", [("ASI294MM",16000,32000),("ASI294MC",16000,32000),("Poseidon",21845,43691)])
def test_flat_raw_mean(model,red,green):
    from astroapp import flats
    raw=np.zeros((60,60),dtype=np.uint16)
    center=raw[20:40,20:40]
    center[::2,::2]=center[1::2,1::2]=red
    center[::2,1::2]=center[1::2,::2]=green
    measured=flats.measure(raw,65535,"RGGB")
    assert measured.channels=={"R":red,"G1":green,"G2":green,"B":red}
    target=flats.target_fraction(model,None,flats.Settings())*65535
    assert measured.mean==pytest.approx(target,abs=1)
    assert measured.factor(target,0) is None
    assert flats.measure(raw,65535,"GRBG").channels["G1"]==red


def test_capture_file_browser_copy_move_delete_and_offline_volumes(state_dir, monkeypatch):
    from astroapp import acquisition
    source, usb = state_dir / "images", state_dir / "usb"
    (source / "target").mkdir(parents=True)
    usb.mkdir()
    filename = "camera_target_2026-12-11_20:30:00_00001.fits"
    relative = "target/" + filename
    (source / relative).write_bytes(b"FITS")
    (source / "linked").symlink_to(usb, target_is_directory=True)
    monkeypatch.setattr(acquisition, "mounted_storage",
                        lambda: [{"id": "usb", "path": str(usb), "usb": True, "filesystem": "vfat"}])
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('files',1,0,'camera','Files','{}',0,'COMPLETED',NULL,NULL,0)")
            db.execute("INSERT INTO exposure_records VALUES('files',1,?,'test.jpg','{}',0)", (relative,))
            db.execute("INSERT INTO exposure_records VALUES('files',2,'offline.fits','offline.jpg','{}',0)")
            db.execute("INSERT INTO exposure_storage VALUES('files',2,'/mnt/absent-archive')")
        url = "/api/acquisition/files"
        roots = client.get(url).json()["roots"]
        assert {r["path"] for r in roots} == {str(source), str(usb)}
        assert all(set(r) == {"path", "current"} for r in roots)
        assert [entry["name"] for entry in client.get(url, params={"root": str(source)}).json()["entries"]] == ["target"]
        assert client.get(url, params={"root": str(source), "folder": "linked"}).status_code == 409
        assert client.get(url, params={"root": str(source), "folder": ".."}).status_code == 422

        def transfer(action):
            result = client.post(url, json={"action": action, "paths": ["target"], "root": str(source), "mount_id": "usb"})
            assert result.is_success, result.text
            for _ in range(50):
                progress = client.get("/api/acquisition/usb-export").json()
                if progress["state"] != "moving":
                    break
                time.sleep(.02)
            assert progress["state"] == "finished" and not progress["errors"], progress

        copied = usb / relative.replace(":", "-")
        transfer("copy")
        assert copied.read_bytes() == b"FITS"
        assert (source / relative).exists()
        copied.unlink()
        transfer("move")
        assert copied.read_bytes() == b"FITS"
        assert not (source / "target").exists()
        assert acquisition.saved_fits("files", 1) == copied
        deleted = client.post(url, json={"action": "delete", "paths": ["target"], "root": str(usb)})
        assert deleted.json() == {"removed": 2, "errors": []}
        assert not copied.exists()


def test_capture_filename_settings(state_dir):
    from datetime import datetime, timezone
    from astroapp.acquisition import Group, FilenameOptions, frame_path, filename_options

    with TestClient(app) as client:
        authenticate(client)
        settings = {"bin": True, "temperature": True, "exposure": True, "gain": True,
                    "filter": True, "manual_filter": "H-alpha"}
        assert client.put("/api/storage/filenames", json={**settings,"manual_filter":"x"*21}).status_code == 422
        assert client.put("/api/storage/filenames", json=settings).json() == settings
        stamp = datetime(2026, 12, 11, 21, 34, 56, tzinfo=timezone.utc)
        group = Group(seconds=120)
        assert str(frame_path("Target", "Camera model", group, stamp, 2, filename_options(),
                              {"GAIN": 120, "CCD-TEMP": -10, "XBINNING": 1, "FILTER":"H-alpha"})) == (
            "Target/2026-12-11/Light/Camera-model_Target_Bin1_120s_-10C_2026-12-11_21:34:56_H-alpha_Gain120_00002.fits"
        )
        assert frame_path("M31", "Cam", group, stamp, 1, FilenameOptions(bin=False, temperature=False), {}).name == (
            "Cam_M31_2026-12-11_21:34:56_00001.fits"
        )


def test_autorun_rejects_calibration_groups_in_single_and_parallel_plans(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        plan = {"server_id": 1, "camera": 1, "target": "Test", "workspace": "autorun",
                "groups": [{"seconds": 1, "frame": "Dark"}]}
        single = client.post("/api/acquisition", json=plan)
        parallel = client.post("/api/acquisition/parallel", json={"plans": [plan, {**plan, "camera": 2}]})
        for response in (single, parallel):
            assert response.status_code == 422
            assert response.json()["detail"] == "AutoRun captures Light frames only"


def test_connect_restores_camera_setpoint_but_respects_off(state_dir, monkeypatch):
    calls = []
    async def read(url, path, **params):
        return path.rsplit("/", 1)[-1] != "cooleron"

    async def write(url, path, **params):
        calls.append((path.rsplit("/", 1)[-1], params))

    async def defaults(*args):
        pass

    async def devices(url):
        return [{"DeviceNumber": 80, "DeviceType": "camera", "UniqueID": "camera-80"}]

    monkeypatch.setattr(local_indi, "devices", devices)
    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    monkeypatch.setattr(local_indi, "apply_camera_default", defaults)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(80,'Camera','camera')")
            db.execute("INSERT INTO camera_cooling_settings VALUES(80,-10)")
        request = "/api/servers/1/devices/camera/80/connection"
        assert client.put(request, json={"connected": True}).status_code == 200
        assert calls == [("connected", {"Connected": True}), ("cooleron", {"CoolerOn": True}),
                         ("setccdtemperature", {"SetCCDTemperature": -10})]
        calls.clear()
        with connection() as db:
            db.execute("INSERT INTO app_metadata VALUES('cooler_enabled:80','0')")
        assert client.put(request, json={"connected": True}).status_code == 200
        assert calls == [("connected", {"Connected": True})]


def test_dslr_rejects_side_by_side_and_guiding(state_dir):
    from astroapp.guiding import profile_for
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO indi_devices(id,name,kind) VALUES(80,'Canon DSLR EOS 6D','camera')")
        plan = {"server_id": 1, "camera": 80, "target": "Test", "groups": [{"seconds": 1}]}
        assert client.post("/api/acquisition/parallel",json={"plans":[plan,{**plan,"camera":81}]}).status_code == 422
        assert client.post("/api/profiles/connect",json={"slots":{"guide":80}}).status_code == 422
        with pytest.raises(ValueError,match="cannot be used as guide"):
            profile_for(80,81)


def test_profile_only_connects_saved_slots_and_names_offline_devices(state_dir, monkeypatch):
    requested = []
    writes = []
    state = {}

    async def discover(url, *, only=None):
        requested.append(only)
        return [{"DeviceType":"camera","DeviceNumber":1,"DeviceName":"Saved camera"}]

    async def read(url, path):
        return state.get(path, False)

    async def write(url, path, **params):
        writes.append(path)
        state[path] = params["Connected"]

    monkeypatch.setattr(local_indi, "refresh_devices", discover)
    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            ident = db.execute("INSERT INTO rig_profiles(name,configuration) VALUES(?,?)", ("Test profile", json.dumps({
                "slots": {"main": 1, "mount": 3}, "connected_devices": [1, 2, 3],
                "device_settings": {"3": {"device_name": "Offline mount"}},
            }))).lastrowid
        response = client.post("/api/profiles/connect", json={"profile_id": ident, "slots": {"eaf": 2}, "discover_all": True})
        assert response.status_code == 200
        expected = {"mount": "Offline mount is offline. Attach it and refresh local devices."}
        assert response.json() == {"errors": expected, "disconnected": expected}
        assert requested == [{1, 3}]
        assert writes == ["/devices/camera/1/connected"]


def test_refresh_excludes_unplugged_serial_devices_and_clears_stale_connection(state_dir, monkeypatch):
    import asyncio

    class SerialDriver(dict):
        enable = True

    backend = {name: SerialDriver(DEVICE_PORT=True) for name in ("Unplugged mount", "Unused focuser")}
    entries = [
        {"DeviceName":"Unplugged mount","DeviceType":"telescope","DeviceNumber":1,"Connected":True},
        {"DeviceName":"Unused focuser","DeviceType":"focuser","DeviceNumber":2,"Connected":False},
    ]
    commands = []

    async def listed(url):
        return entries

    async def command(url, path, **parameters):
        commands.append((path, parameters))

    async def get_properties():
        pass

    class Backend(dict):
        serial_sessions = {}
        send_getProperties = staticmethod(get_properties)

    migrate()
    with connection() as db:
        db.executemany("INSERT INTO indi_devices(id,name,kind) VALUES(?,?,?)", [
            (entry["DeviceNumber"],entry["DeviceName"],entry["DeviceType"]) for entry in entries
        ])
    monkeypatch.setattr(local_indi, "service", lambda url: Backend(backend))
    monkeypatch.setattr(local_indi, "devices", listed)
    monkeypatch.setattr(local_indi, "serial_inventory", dict)
    monkeypatch.setattr(local_indi, "serial_port", lambda device: None)
    monkeypatch.setattr(local_indi, "put", command)
    assert asyncio.run(local_indi.refresh_devices(local_indi.URL)) == []
    assert commands == [("/devices/telescope/1/connected", {"Connected": False})]


def test_device_profile_save_links_guide_scope_without_replacing_site_or_planner(state_dir):
    from astroapp.guiding import GuideProfile

    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            scope = db.execute("INSERT INTO equipment(category,model,properties) VALUES(?,?,?)",
                               ("Guide scope","Test guide scope",json.dumps({"focal_length_mm":240}))).lastrowid
            settings = GuideProfile(name="Guide",camera=4,mount=2,focal_length=120)
            guide = db.execute("INSERT INTO guide_profiles(name,camera,mount,settings,modified) VALUES(?,?,?,?,?)",
                               ("Guide",4,2,settings.model_dump_json(),0)).lastrowid
        plan = {"preTasks":{"center":False}}
        created = client.post("/api/profiles", json={"name":"Saved rig","slots":{"mount":2,"guide":4},
                              "location":{"latitude":10,"longitude":-84},"minimum_altitude":30,"planner":plan})
        assert created.status_code == 201, created.text
        response = client.put(f"/api/profiles/{created.json()['id']}/devices", json={
            "slots":{"mount":2,"guide":4},"guide_scope_id":scope,"guiding_profile_id":guide,
            "centering":{"filters":{"1":{"gain":180}}},
        })
        assert response.status_code == 200, response.text
        saved = response.json()
        assert saved["planner"] == plan and saved["location"]["longitude"] == -84
        assert saved["centering"]["filters"]["1"]["gain"] == 180
        assert client.get("/api/guiding").json()["profiles"][0]["focal_length"] == 240


def test_manual_focuser_can_stop_during_video(state_dir, monkeypatch):
    import asyncio
    from astroapp import acquisition

    async def run(server):
        moving = False
        position = 100
        started = asyncio.Event()

        async def get(url, path):
            return {"connected": True, "absolute": True, "ismoving": moving, "position": position,
                    "maxstep": 1000, "maxincrement": 1000}[path.rsplit("/", 1)[1]]

        async def put(url, path, **values):
            nonlocal moving, position
            if path.endswith("/move"):
                assert values["Position"] == 500
                moving = True
                started.set()
            else:
                assert path.endswith("/halt")
                moving = False
                position = 180

        monkeypatch.setattr(local_indi, "get", get)
        monkeypatch.setattr(local_indi, "put", put)
        monkeypatch.setattr(acquisition.coordinator, "controls", asyncio.Lock())
        monkeypatch.setattr(acquisition.coordinator, "video_cameras", {(local_indi.URL, 1)})
        task = asyncio.create_task(acquisition.manual_focuser_position(
            local_indi.URL, "/devices/focuser/7/", 500.))
        await asyncio.wait_for(started.wait(), 2)
        assert await acquisition.stop_manual_focuser(server, 7) == {"requested": True}
        assert await asyncio.wait_for(task, 2) == {"position": 180, "stopped": True}

    with TestClient(app) as client:
        authenticate(client)
        server = client.get("/api/servers").json()[0]["id"]
    asyncio.run(run(server))


@pytest.mark.parametrize("action", ["copy", "move"])
def test_usb_transfer_cancels_before_publishing_partial_file(state_dir, monkeypatch, action):
    from threading import Event
    from astroapp import acquisition, capture_files

    source, usb = state_dir / "images", state_dir / "usb"
    source.mkdir()
    usb.mkdir()
    for name in ("a.ser", "b.ser"):
        (source / name).write_bytes(b"capture")
    monkeypatch.setattr(acquisition, "mounted_storage",
                        lambda: [{"id": "usb", "path": str(usb), "usb": True}])
    staged, release = Event(), Event()
    real_fsync = capture_files.os.fsync

    def pause_second_file(fd):
        if (usb / "a.ser").exists() and acquisition.usb_transfer["moved"] == 1:
            staged.set()
            assert release.wait(3)
        real_fsync(fd)

    monkeypatch.setattr(capture_files.os, "fsync", pause_second_file)
    with TestClient(app) as client:
        authenticate(client)
        endpoint = "/api/acquisition/usb-export"
        assert client.post("/api/acquisition/files", json={
            "action": action, "paths": ["b.ser", "a.ser"], "root": str(source), "mount_id": "usb"
        }).is_success
        try:
            assert staged.wait(3)
            assert client.post(endpoint + "/cancel").json()["state"] == "cancelling"
            assert client.post("/api/acquisition/usb-eject", json={"mount_id": "usb"}).status_code == 409
        finally:
            release.set()
        for _ in range(60):
            result = client.get(endpoint).json()
            if result["state"] == "cancelled":
                break
            time.sleep(.02)
        assert result["state"] == "cancelled"
        assert result["moved"] == 1
        assert sorted(path.name for path in usb.iterdir()) == ["a.ser"]
        assert (usb / "a.ser").read_bytes() == b"capture"
        assert (source / "b.ser").read_bytes() == b"capture"
        assert (source / "a.ser").exists() == (action == "copy")


def test_none_guide_scope_skips_saved_guide_camera(state_dir, monkeypatch):
    async def discover(url, *, only=None):
        assert only == set()
        return []

    monkeypatch.setattr(local_indi, "refresh_devices", discover)
    with TestClient(app) as client:
        authenticate(client)
        result = client.post("/api/profiles", json={
            "name": "Unguided", "slots": {"guide": 31}, "guiding_disabled": True,
            "location": {"latitude": 10, "longitude": -84}, "minimum_altitude": 25,
        })
        assert result.status_code == 201
        saved = client.get("/api/profiles").json()[0]
        assert saved["guiding_disabled"] is True and saved["guide_scope_id"] is None
        assert saved["slots"] == {"guide": 31}
        response = client.post("/api/profiles/connect", json={"profile_id": saved["id"], "slots": {"efw": 32}})
        assert response.json() == {"errors": {}, "disconnected": {}}


def test_active_profile_and_preferences_are_server_owned(state_dir, monkeypatch):
    from astroapp import focus
    async def devices(url):
        return []
    monkeypatch.setattr(local_indi, "present_devices", devices)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            telescope = db.execute("INSERT INTO equipment(category,model) VALUES('Telescope','Test telescope')").lastrowid
            scope = db.execute("INSERT INTO equipment(category,model) VALUES('Guide scope','Test guide scope')").lastrowid
        payload = {"name":"Shared","slots":{"main":1,"eaf":2},"location":{"latitude":10,"longitude":-84},
                   "minimum_altitude":25,"telescope_id":telescope,"guide_scope_id":scope,"optical_multiplier":.7}
        result = client.post("/api/profiles",json=payload)
        assert result.status_code == 201, result.text
        ident = result.json()["id"]
        assert client.put("/api/profiles/active",json={"ident":ident}).is_success
        path = f"/api/profiles/{ident}/preferences"
        assert client.put(path,json={"astroapp.focus.settings":json.dumps({"step":40,"backlash":0}),
                                     "astroapp.exposure-groups.AutoRun":"[]"}).is_success
        monkeypatch.setattr(focus.run,"state",{"state":"Completed","action":"backlash","camera":1,"focuser":2,
                                              "backlash_result":{"recommended":44}})
        assert client.post(f"/api/focus/apply-backlash/{ident}").json()["backlash"] == 44
        assert client.put(f"/api/profiles/{ident}/devices",json={**payload,"optical_multiplier":.8}).is_success
        # Independent browser session retrieves the same configuration from the server.
        client.cookies.clear()
        assert client.post("/api/login",json={"password":"integration-test-password"}).is_success
        loaded = client.get("/api/profiles/active").json()
        assert loaded["id"] == ident
        assert loaded["guide_scope_id"] == scope and loaded["optical_multiplier"] == .8
        assert json.loads(loaded["preferences"]["astroapp.focus.settings"]) == {"step":40,"backlash":44}
        assert loaded["preferences"]["astroapp.exposure-groups.AutoRun"] == "[]"


def test_relative_focuser_step_uses_actual_position_and_second_press_stops(state_dir,monkeypatch):
    import asyncio
    from astroapp import acquisition
    async def exercise():
        position,moving=320,False
        started=asyncio.Event()
        async def read(url,path):
            return {"connected":True,"absolute":True,"position":position,"ismoving":moving,
                    "maxstep":1000,"maxincrement":100}[path.rsplit("/",1)[1]]
        async def write(url,path,**params):
            nonlocal position,moving
            if path.endswith("/move"):
                assert params["Position"]==370
                moving=True
                started.set()
            elif path.endswith("/halt"):
                moving=False
                position=335
        monkeypatch.setattr(local_indi,"get",read)
        monkeypatch.setattr(local_indi,"put",write)
        monkeypatch.setattr(acquisition,"coordinator",acquisition.Coordinator())
        base="/devices/focuser/7/"
        task=asyncio.create_task(acquisition.manual_focuser_position(local_indi.URL,base,None,delta=50))
        await asyncio.wait_for(started.wait(),2)
        stopped=await acquisition.manual_focuser_position(local_indi.URL,base,None,delta=-50)
        assert stopped=={"position":335,"stopped":True}
        assert await asyncio.wait_for(task,2)==stopped
    asyncio.run(exercise())


def test_profile_mount_clock_matches_sync_timestamp():
    from datetime import datetime
    from astroapp.acquisition import profile_mount_clock
    manual = datetime(2026,7,1,12,0)
    assert profile_mount_clock("America/New_York",manual,True)["utc"] == "2026-07-01T16:00:00+00:00"
    assert profile_mount_clock("America/New_York",manual,False)["utc"] == "2026-07-01T17:00:00+00:00"
    assert profile_mount_clock("America/Costa_Rica",manual,False)["local"] == "2026-07-01T12:00:00-06:00"


def test_meridian_queue_phases_and_completed_history(state_dir,monkeypatch):
    from astroapp import acquisition

    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO acquisition_jobs VALUES('flip-test',1,0,'fixture','Target',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups":[{"count":1}]}),))
        def current():
            return next(j for j in client.get("/api/acquisition").json() if j["id"]=="flip-test")["meridian"]
        monkeypatch.setitem(acquisition.meridian_progress,"flip-test",{"phase":"countdown","due":1000})
        assert current()=={"phase":"countdown","due":1000}
        monkeypatch.setitem(acquisition.meridian_progress,"flip-test",{"phase":"waiting","started_at":900,"due":1000})
        assert current()["started_at"]==900
        monkeypatch.setitem(acquisition.meridian_progress,"flip-test",{"phase":"flipping"})
        assert current()["phase"]=="flipping"
        with connection() as db:
            db.execute("INSERT INTO acquisition_meridian_flips VALUES('flip-test',1,1100)")
        acquisition.meridian_progress.pop("flip-test")
        assert current()=={"phase":"completed","completed_at":1100}


def test_manual_plan_mismatch_is_rejected_before_queueing(state_dir,monkeypatch):
    import astropy.units as u
    from astropy.coordinates import SkyCoord
    from astroapp import acquisition

    async def identity(*args):
        return "fixture"

    class Mount:
        def __init__(self,url,config):
            self.config=config
        async def preflight(self):
            return None
        async def belief(self):
            return SkyCoord(16.8*u.deg,3.85*u.deg,frame="icrs")

    monkeypatch.setattr(acquisition,"camera_identity",identity)
    monkeypatch.setattr(acquisition.motion,"identity",identity)
    monkeypatch.setattr(acquisition.motion,"Mount",Mount)
    monkeypatch.setattr(acquisition.shutil,"which",lambda _: "/usr/bin/solve-field")
    with TestClient(app) as client:
        authenticate(client)
        response=client.post("/api/acquisition",json={
            "server_id":1,"camera":1,"target":"NGC1952","groups":[{"seconds":30}],
            "mount":{"server_id":1,"number":2,"latitude":9.9346,"longitude":-84.0706,"elevation":1230},
            "pointings":[{"ra":83.6332083,"dec":22.0144722}],"pre_tasks":{"center":False},
            "meridian_flip":{}
        })
        assert response.status_code==409,response.text
        assert "Plan pointing mismatch" in response.json()["detail"]
        assert client.get("/api/acquisition").json()==[]


def test_flat_mono_offset_limits_and_saturation():
    from astroapp import flats
    raw=np.full((60,60),12000,dtype=np.uint16)
    measured=flats.measure(raw,65535)
    assert measured.factor(24000,2000)==pytest.approx(2.2)
    assert flats.measure(np.full_like(raw,65535),65535).factor(24000,0)==.5
    raw[::2,::2]=55000
    assert flats.measure(raw,65535,"RGGB").factor(24000,0)==.5
    assert flats.full_scale(raw.astype(np.uint8),65535)==255
    assert flats.full_scale(raw,4095)==4095
    assert flats.target_fraction("ASI294MC",None,flats.Settings(target_percent=40))==.4


def test_flat_panel_bisection():
    import asyncio
    from astroapp import flats
    class Panel:
        low, high, level = 0,100,0
        async def set(self,level):
            self.level=round(level)
    panel=Panel()
    async def probe(seconds,attempt):
        assert seconds==5
        pixels=np.full((60,60),min(65535,round(65535*(panel.level/100)**2)),dtype=np.uint16)
        return flats.measure(pixels,65535),None
    assert asyncio.run(flats.tune(probe,.5,5,.1,10,panel))[0]==5
    assert panel.level==pytest.approx(71,abs=2)


def test_visibility_excludes_below_horizon_and_short_window(state_dir):
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            db.execute("INSERT INTO celestial_catalogs VALUES(4242,'fixture','fixture')")
            db.executemany("""INSERT INTO celestial_objects(catalog_id,name,aliases,ra,dec,object_type)
                              VALUES(4242,?,'visibility fixture',0,?,'Star')""",
                           [("North",89),("South",-89)])
        params = {"start":"2026-12-08T04:00:00Z","at":"2026-12-08T04:30:00Z",
                  "latitude":45,"longitude":-84,"name":"visibility fixture","min_altitude":20,"minimum_hours":4}
        result=client.post("/api/astronomy/visible-targets",json=params)
        assert result.status_code==200
        assert [target["name"] for target in result.json()["targets"]]==["North"]
        assert client.get("/api/catalog/objects?q=Sh2-155").json()[0]["name"]=="Sh2-155"


def test_connect_all_discovers_devices_for_new_empty_saved_profile(state_dir, monkeypatch):
    connected = set()
    scans = []

    async def discover(url, *, only=None):
        scans.append(only)
        return [{"DeviceType":"camera","DeviceNumber":1,"DeviceName":"New camera"},
                {"DeviceType":"focuser","DeviceNumber":2,"DeviceName":"New focuser"}]

    async def read(url, path, **kwargs):
        return path in connected

    async def write(url, path, **params):
        connected.add(path)

    monkeypatch.setattr(local_indi, "refresh_devices", discover)
    monkeypatch.setattr(local_indi, "get", read)
    monkeypatch.setattr(local_indi, "put", write)
    with TestClient(app) as client:
        authenticate(client)
        with connection() as db:
            ident = db.execute("INSERT INTO rig_profiles(name,configuration) VALUES(?,?)",
                               ("New profile", json.dumps({"slots": {}}))).lastrowid
        response = client.post("/api/profiles/connect", json={"profile_id": ident, "slots": {}, "discover_all": True})
        assert response.status_code == 200
        assert response.json() == {"errors": {}, "verified": 2, "slots": {"main": 1, "eaf": 2}}
        assert scans == [None]
        assert connected == {"/devices/camera/1/connected", "/devices/focuser/2/connected"}


@pytest.mark.parametrize("seconds,slow", [(1.048576, False), (2, True), (None, None)])
def test_usb_write_speed_cleans_up_and_preserves_existing_files(state_dir, monkeypatch, seconds, slow):
    from types import SimpleNamespace
    from astroapp import acquisition, capture_files

    drive = state_dir / "usb"
    drive.mkdir()
    existing = drive / "speedtest.bin"
    existing.write_bytes(b"existing data")
    with capture_files.directory(drive) as fd:
        mount_id = next(line.split()[1] for line in capture_files.Path(f"/proc/self/fdinfo/{fd}").read_text().splitlines()
                        if line.startswith("mnt_id:"))
    mount = {"id": f"{mount_id}:{drive}", "path": str(drive), "usb": True, "writable": True}
    monkeypatch.setattr(acquisition, "mounted_storage", lambda: [mount])
    if seconds is not None:
        times = iter([0, seconds])
        monkeypatch.setattr(capture_files, "time", SimpleNamespace(perf_counter=lambda: next(times)))

    def sync(fd):
        assert capture_files.os.fstat(fd).st_size == 100 * 1024**2
        if seconds is None:
            raise OSError("USB write failed")

    with TestClient(app) as client:
        url = "/api/acquisition/files/usb-speed"
        data = {"mount_id": mount["id"]}
        assert client.post(url, json=data).status_code == 401
        authenticate(client)
        assert client.post(url, json={"mount_id": "/tmp"}).status_code == 409
        with monkeypatch.context() as mock:
            mock.setattr(capture_files.os, "fsync", sync)
            response = client.post(url, json=data)
        if seconds is None:
            assert response.status_code == 409
        else:
            assert response.status_code == 200
            assert response.json()["mb_per_second"] == pytest.approx(104.8576 / seconds)
            assert response.json()["slow"] is slow
        assert list(drive.iterdir()) == [existing]
        assert existing.read_bytes() == b"existing data"
