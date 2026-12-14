import asyncio

import numpy as np
import pytest
from fastapi import HTTPException

from astroapp import guiding
from astroapp.guide_measurements import AxisCorrection, calibration_matrix, guide_displacement, guide_stars


def test_calibration_recovers_rotated_axes():
    ra = np.array([4.,2.])
    dec = np.array([-2.,4.])
    matrix = calibration_matrix([(i,ra*i) for i in range(4)],[(i,dec*i) for i in range(4)])
    assert np.allclose(matrix,np.column_stack((ra,dec)))


def test_calibration_fits_repeatable_motion_around_an_isolated_declination_jump():
    ra = [[-1.16,-1.05],[-3.34,-.79],[-6.18,-1.14],[-9.07,-1.51],[-11.07,-1.08],[-13.64,-1.19],
          [-16.02,-2.17],[-17.85,-2.56],[-20.53,-2.79],[-23.02,-2.81],[-26.09,-3.03]]
    dec = [[2.88,.38],[4.29,-.16],[5.01,-1.79],[5.20,-3.40],[6.89,-19.32],
           [7.10,-20.86],[7.42,-22.83],[7.49,-23.78],[7.90,-26.60]]
    def timed(points):
        return [(index*.893, point) for index,point in enumerate(points, 1)]
    matrix = calibration_matrix(timed(ra), timed(dec))
    assert matrix[:,0] == pytest.approx([-2.73,-.27],abs=.2)
    assert matrix[:,1] == pytest.approx([.4,-1.9],abs=.4)

    jump_only = [[0., 0.]]*4 + [[0., -22.]]*5
    with pytest.raises(ValueError, match="Dec calibration did not get enough repeatable"):
        calibration_matrix(timed(ra), timed(jump_only))


def test_multistar_rejects_hot_pixel_and_recovers_subpixel_displacement():
    rng=np.random.default_rng(2)
    y,x=np.mgrid[:128,:128]
    positions=[(30.2,30.3),(71.2,61.8),(52.3,90.7)]
    def frame(dx,dy):
        pixels=rng.normal(200,2,x.shape)
        for sx,sy in positions:
            pixels+=2200*np.exp(-((x-sx-dx)**2+(y-sy-dy)**2)/4)
        pixels[88,30]=45000
        return pixels
    reference=guide_stars(frame(0,0),65535)
    stars=guide_stars(frame(.42,-.35),65535)
    assert len(reference)==len(stars)==3
    assert np.allclose(guide_displacement(reference,stars,[0,0],5),[.42,-.35],atol=.08)


def test_predictive_correction_leads_the_periodic_error():
    axis=AxisCorrection()
    for t in range(131):
        error=np.sin(t*2*np.pi/60)
        correction=axis.correction(error,t,"predictive",1,0,60,10,2)
    assert correction < -error


def test_guiding_refuses_dither_during_exposure(monkeypatch):
    monkeypatch.setattr(guiding.guider,"mode","Guiding")
    monkeypatch.setattr(guiding.acquisition.coordinator,"active",{"camera":object()})
    with pytest.raises(HTTPException,match="Wait for active exposures"):
        asyncio.run(guiding.dither_now(guiding.GuideAction()))


def test_server_guider_calibrates_and_corrects_a_simulated_mount(tmp_path, monkeypatch):
    from astroapp.database import connection, migrate
    monkeypatch.setenv("ASTROAPP_DB",str(tmp_path/"astro.sqlite"))
    migrate()
    guider=guiding.Guider()
    xy=np.zeros(2)
    mount_response=np.array([[5.,-2.],[2.,5.]])
    calls=[]
    profile=guiding.GuideProfile(name="Sim",camera=2,mount=4,focal_length=200,calibration_ms=800,
                                 calibration_steps=5,frame_delay=0,exposure=.05,settle_seconds=1)
    with connection() as db:
        db.execute("INSERT INTO guide_profiles VALUES(1,?,?,?,?,?)",
                   (profile.name,profile.camera,profile.mount,profile.model_dump_json(),0.))
    y,x=np.mgrid[:100,:100]
    origins=np.array([[25.5,28.3],[60.2,40.1],[44.9,70.1]])

    class Camera:
        def __init__(self,*args):
            pass
        async def read(self,name,optional=False):
            return {"connected":True,"camerastate":0,"pixelsizex":3.75,"maxbinx":1,"maxbiny":1,
                    "camerasizex":100,"camerasizey":100,"numx":100,"numy":100,"maxadu":65535}[name]
        async def write(self,*args,**kwargs):
            pass

    async def check_mount():
        pass

    async def context():
        return {"camera":"sim-cam","mount":"sim-mount","pier":0}

    async def pulse(axis, seconds):
        calls.append((axis,seconds))
        xy[:] += mount_response[:,axis]*seconds
        return round(seconds*1000)

    async def expose(*args):
        pixels=np.full(x.shape,100.)
        for center in origins+xy:
            pixels+=1800*np.exp(-((x-center[0])**2+(y-center[1])**2)/4)
        return pixels.astype(np.uint16)

    async def calibration_step(profile, *, scale):
        return {"ra_ms":800,"dec_ms":800,"steps":5,"saved":False}

    monkeypatch.setattr(guiding, "profile_calibration_step", calibration_step)
    monkeypatch.setattr(guiding.acquisition,"Camera",Camera)
    for name,value in {"check_mount":check_mount,"calibration_context":context,"pulse":pulse,"expose":expose}.items():
        monkeypatch.setattr(guider,name,value)

    async def simulate():
        await guider.configure(1,profile,"Calibrating")
        await asyncio.wait_for(guider.task,5)
        assert not guider.error
        assert np.allclose(guider.matrix,mount_response,atol=.08)
        await guider.configure(1,profile,"Guiding")
        try:
            for _ in range(100):
                if guider.reference and guider.history:
                    break
                await asyncio.sleep(.01)
            xy[:] += [3,1.5]
            for _ in range(100):
                if np.linalg.norm(xy)<1:
                    break
                await asyncio.sleep(.01)
            assert np.linalg.norm(xy)<1
            assert any(row["ra_ms"] for row in guider.history)
        finally:
            await guider.stop_capture()
        assert guider.mode=="Idle"
    asyncio.run(simulate())


def test_dark_matching_and_hot_pixel_correction(tmp_path, monkeypatch):
    from astroapp.database import connection, migrate
    from astroapp.images import write_fits_atomic
    monkeypatch.setenv("ASTROAPP_DB",str(tmp_path/"astro.sqlite"))
    migrate()
    profile = guiding.GuideProfile(name="Dark fixture", camera=2, mount=3, focal_length=200)
    compatibility = {"CAMUID":"fixture","XBINNING":1,"GAIN":10,"CCD-TEMP":0}
    dark = np.full((12,12),100,dtype=np.uint16)
    dark[5,5]=2100
    name = "fixture.fits"
    write_fits_atomic(guiding.dark_directory()/name,dark,{**compatibility,"EXPTIME":1.5})
    with connection() as db:
        db.execute("INSERT INTO guide_profiles VALUES(1,?,?,?,?,?)",
                   (profile.name,2,3,profile.model_dump_json(),0))
        db.execute("INSERT INTO guide_darks VALUES(?,?,?,?)",(guiding.dark_key(compatibility,1.5),1,name,0))
    assert guiding.load_dark(compatibility,2.0) is None
    assert guiding.load_dark({**compatibility,"GAIN":11},1.5) is None
    signal = dark+20
    signal[5,5]+=2000
    corrected = guiding.subtract_dark(signal,guiding.load_dark(compatibility,1.5))
    assert np.all(corrected==20)
    assert signal[5,5]==4120


def test_assisted_calibration_points_east_of_meridian_and_sizes_each_axis():
    from astropy import units as u
    from astropy.coordinates import EarthLocation, TETE
    from astropy.time import Time
    location = EarthLocation.from_geodetic(-84*u.deg,10*u.deg)
    stamp = Time("2026-12-10T05:00:00",scale="utc")
    target = guiding.calibration_target(location,stamp,25).transform_to(TETE(obstime=stamp,location=location))
    sidereal = stamp.sidereal_time("apparent",longitude=location.lon)
    assert (target.ra-sidereal).wrap_at(180*u.deg).deg == pytest.approx(4,abs=.002)
    assert target.dec.deg == pytest.approx(0,abs=.002)
    for pier, offset in [(0, -4), (1, 4)]:
        same_side = guiding.calibration_target(location,stamp,25,pier).transform_to(TETE(obstime=stamp,location=location))
        assert (same_side.ra-sidereal).wrap_at(180*u.deg).deg == pytest.approx(offset,abs=.002)
        assert same_side.dec.deg == pytest.approx(0,abs=.002)
    assert guiding.calibration_pulses(4,.5,.25) == (1067, 2133, 13)
    assert guiding.calibration_pulses(4,.5,.25,(1000,2000)) == (1000, 2000, 14)
    scale = 206.265 * 5.86 / 450
    assert guiding.calibration_pulses(scale,.25,.25)[:2] == (1433, 1433)


def test_assisted_calibration_requires_confirmation():
    with pytest.raises(HTTPException,match="Confirm"):
        asyncio.run(guiding.assisted_calibration(guiding.GuideAction(profile=1)))


def test_side_by_side_dithers_once_after_every_camera_is_ready(monkeypatch):
    from types import SimpleNamespace
    coordinator = guiding.acquisition.Coordinator()
    plan = SimpleNamespace(cohort="dither-test", cohort_size=3, camera=1)
    events = []
    async def simulate():
        settled = asyncio.Event()
        async def settle(_stop):
            events.append("settling")
            await settled.wait()
        def dither(distance, ra_only):
            assert (distance,ra_only)==(5,True)
            events.append("dither")
        monkeypatch.setattr(guiding,"dither",dither)
        monkeypatch.setattr(guiding,"guider",SimpleNamespace(profile=SimpleNamespace(settle_timeout=60,dither_timeout=60),settle=settle))
        async def camera():
            await coordinator.prepare_guided_frame(plan,2,asyncio.Event(),lambda *args:None,5,True)
            events.append("expose")
        tasks = [asyncio.create_task(camera()) for _ in range(2)]
        await asyncio.sleep(.01)
        assert not events
        tasks.append(asyncio.create_task(camera()))
        await asyncio.sleep(.01)
        assert events == ["dither","settling"]
        settled.set()
        await asyncio.wait_for(asyncio.gather(*tasks),1)
        assert events == ["dither","settling","expose","expose","expose"]
    asyncio.run(simulate())


def test_comet_guide_lock_tracks_sky_drift_across_rate_changes(monkeypatch):
    import numpy as np
    clock = [10.]
    guider = guiding.Guider()
    guider.matrix = np.diag([3., 4.])
    guider.scale = 2
    monkeypatch.setattr(guiding.time, "monotonic", lambda: clock[0])
    guider.set_comet_drift(720, -360)
    assert np.allclose(guider.comet_offset(20), [-1, -.5])
    clock[0] = 20
    guider.set_comet_drift(0, 360)
    assert np.allclose(guider.comet_offset(20), [-1, -.5])
    assert np.allclose(guider.comet_offset(30), [-1, 0])


def test_normal_stop_drains_guide_frame_without_aborting_camera(monkeypatch):
    from types import SimpleNamespace

    guider = guiding.Guider()
    guider.profile = SimpleNamespace(timeout=2)
    writes = []

    class Camera:
        url = "indi"
        base = "/devices/camera/1/"

        async def write(self, member, **params):
            writes.append(member)
            guider.stop.set()

        async def read(self, member):
            return 0 if member == "camerastate" else len(writes) == 2

    camera = Camera()
    original_read = camera.read
    polls = 0

    async def read(member):
        nonlocal polls
        if member == "imageready":
            polls += 1
            return polls == 2
        return await original_read(member)

    camera.read = read

    async def download(*args):
        return "guide frame"

    monkeypatch.setattr(guiding.local_indi, "camera_image", download)
    assert asyncio.run(guider.expose(camera, .1, 8, 8, 65535)) == "guide frame"
    assert writes == ["startexposure"]
