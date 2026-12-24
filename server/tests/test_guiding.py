import asyncio
import json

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
    clouds=False
    timed_out=False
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
        nonlocal timed_out
        if timed_out:
            timed_out = False
            raise guiding.GuideExposureTimeout("Missing guide frame")
        pixels=np.full(x.shape,100.)
        for center in ([] if clouds else origins+xy):
            pixels+=1800*np.exp(-((x-center[0])**2+(y-center[1])**2)/4)
        return pixels.astype(np.uint16)

    async def calibration_step(profile, *, scale):
        return {"ra_ms":800,"dec_ms":800,"steps":5,"saved":False}

    monkeypatch.setattr(guiding, "profile_calibration_step", calibration_step)
    monkeypatch.setattr(guiding.acquisition,"Camera",Camera)
    for name,value in {"check_mount":check_mount,"calibration_context":context,"pulse":pulse,"expose":expose}.items():
        monkeypatch.setattr(guider,name,value)

    async def simulate():
        nonlocal clouds, timed_out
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
            timed_out=True
            clouds=True
            for _ in range(100):
                if guider.tracking_only:
                    break
                await asyncio.sleep(.02)
            assert guider.tracking_only and guider.alive
            await guider.wait_for_tracking(asyncio.Event())
            await guider.settle(asyncio.Event())
            clouds=False
            for _ in range(100):
                if not guider.tracking_only:
                    break
                await asyncio.sleep(.02)
            assert not guider.tracking_only and guider.alive
            assert guider.no_stars_since is None
            from astroapp.guide_logs import inspect, export
            report=inspect(guider.session_id)
            assert report["dropped"] >= 1
            assert {"star_loss","guide_timeout","reacquired"} <= {event["event"] for event in report["events"]}
            log=export(guider.session_id).body.decode()
            assert "Guiding Begins at" in log and ",DROP," in log and "Guiding Ends at" in log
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
    from astroapp.guide_measurements import phd2_calibration_step
    assert phd2_calibration_step(4,.5)==1150
    assert phd2_calibration_step(4,.25)==2250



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
        monkeypatch.setattr(guiding,"guider",SimpleNamespace(profile=SimpleNamespace(settle_timeout=60,dither_timeout=60),settle=settle,tracking_only=False))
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


def test_calibration_prefers_a_central_star_and_registration_does_not_reuse_detections():
    from astroapp.guide_measurements import calibration_reference

    stars = [
        {"x": 10, "y": 10, "snr": 100},
        {"x": 49, "y": 51, "snr": 20},
        {"x": 55, "y": 48, "snr": 85},
    ]
    assert calibration_reference(stars, width=100, height=100) is stars[1]
    assert guide_displacement(stars, [stars[1]], [0, 0], 20) is None


@pytest.mark.parametrize("action", ["continue", "halt"])
def test_dither_timeout_policy(monkeypatch, action):
    from types import SimpleNamespace

    guide = guiding.guider

    async def fake_sleep(_):
        return

    clock = iter([0., 31.])
    monkeypatch.setattr(guiding, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    monkeypatch.setattr(guide, "profile", SimpleNamespace(
        dither_timeout=30, dither_settle=5, dither_timeout_action=action))
    monkeypatch.setattr(guide, "dithering", True)
    monkeypatch.setattr(guide, "mode", "Guiding")

    async def run():
        task = asyncio.create_task(fake_sleep(0))
        monkeypatch.setattr(guide, "task", task)
        if action == "continue":
            await guide.settle(asyncio.Event())
        else:
            with pytest.raises(ValueError, match="Dithering did not settle"):
                await guide.settle(asyncio.Event())
        await task
        assert not guide.dithering

    asyncio.run(run())


def test_dec_calibration_uses_engaged_motion_after_backlash_and_ra_drift():
    from astroapp.guide_measurements import engaged_dec_samples

    ra = np.array([0., -1.])
    samples = [(i * .1, np.array([0., i * 1.8])) for i in range(20)]
    samples += [(2 + i * .2, np.array([5. * i, 36. + 2. * i])) for i in range(7)]
    engaged = engaged_dec_samples(samples, ra, minimum_travel=25)
    assert engaged is not None
    assert engaged[0][0] >= 1.9
    assert calibration_matrix([(i, ra * i * 4) for i in range(4)], engaged)[:,1] == pytest.approx([25,0], abs=2)
    assert engaged_dec_samples(samples[:20], ra) is None


def test_saved_matrix_survives_new_guider_and_adjusts_declination(tmp_path, monkeypatch):
    import json
    from astroapp.database import connection, migrate
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "cal.db"))
    migrate()
    context = {"camera":"camera","mount":"mount","focal_length":1450,"binning":1,
               "pier":0,"rate":.5,"declination":0}
    with connection() as db:
        db.execute("INSERT INTO guide_profiles(id,name,camera,mount,settings,modified) VALUES(1,'OAG',1,2,'{}',0)")
        db.execute("INSERT INTO guide_calibrations VALUES(1,?,?,0)",
                   (json.dumps(context), json.dumps([[20,0],[0,20]])))
    state = guiding.Guider()
    state.ident = 1
    state.context = {**context,"declination":60}
    assert state.saved_matrix() == pytest.approx(np.array([[10,0],[0,20]]))
    state.context = {**context,"pier":1,"binning":2}
    assert state.saved_matrix() == pytest.approx(np.array([[-10,0],[0,-10]]))
    state.context = {**context,"camera":"different"}
    assert state.saved_matrix() is None


def test_restart_guider_never_automatically_calibrates(monkeypatch):
    from types import SimpleNamespace
    from astroapp import meridian
    actions = []

    async def configure(ident, settings, action):
        actions.append(action)

    async def settle(stop):
        pass

    fake = SimpleNamespace(matrix=None, configure=configure, settle=settle)
    monkeypatch.setattr(guiding, "guider", fake)
    asyncio.run(meridian.restart_guider(asyncio.Event(), (4, object())))
    assert actions == ["Guiding"]


@pytest.mark.parametrize("action", ["home", "park"])
def test_cloud_home_waits_for_acquisition_and_records_warning(tmp_path, monkeypatch, action):
    from astroapp.database import migrate, connection
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path/"cloud.sqlite"))
    migrate()
    coordinator = guiding.acquisition.Coordinator()
    guide = guiding.Guider()
    monkeypatch.setattr(guiding, "guider", guide)
    commands = []
    async def put(url, path, **params):
        commands.append(path.split("/")[-1])
    async def get(url, path):
        if path.endswith("atpark"):
            return "park" in commands
        return path.endswith("tracking")
    monkeypatch.setattr(guiding.local_indi, "put", put)
    monkeypatch.setattr(guiding.local_indi, "get", get)
    async def simulate():
        stop = asyncio.Event()
        coordinator.active["job"] = (None, None, stop, None)
        with connection() as db:
            plan = json.dumps({"mount":{"number":2},"after_completion":{"mount":action}})
            db.execute("INSERT INTO acquisition_jobs VALUES('job',1,0,'fixture','Test',?,0,'EXPOSING',NULL,NULL,0)", (plan,))
        coordinator.request_cloud_home(2, None, "No guide stars visible for 30 minutes.")
        assert stop.is_set()
        await asyncio.sleep(.01)
        assert not commands
        coordinator.active.clear()
        for _ in range(30):
            if not coordinator.cloud_home_pending:
                break
            await asyncio.sleep(.02)
        assert commands == (["park"] if action == "park" else ["gohome", "tracking"])
        assert ("Mount parked" if action == "park" else "Mount reached home") in guide.error
        assert not coordinator.cloud_home_pending
    asyncio.run(simulate())


@pytest.mark.parametrize("north_works",[True,False])
def test_oag_dec_calibration_handles_backlash_and_direction_retry(monkeypatch,north_works):
    guide=guiding.Guider()
    guide.profile=guiding.GuideProfile(name="OAG",camera=21,mount=3,focal_length=1448.816,
                                       exposure=.05,calibration_ms=67,calibration_dec_ms=67,assume_dec_orthogonal=True)
    guide.scale=.25
    guide.context={"rate":.5,"declination":0}
    guide.calibration_status={"ra_ms":67,"dec_ms":67,"steps":13,"saved":False}
    guide.frame=np.zeros((1000,1600),dtype=np.uint16)
    guide.mode="Calibrating"
    position=np.zeros(2)
    origins=np.array([[800.,500.],[650.,430.],[980.,600.]])
    slack=4.
    last_direction=1
    pulses=[]
    calls=0

    async def pulse(axis,seconds):
        nonlocal slack,last_direction
        pulses.append((axis,seconds))
        if axis==0:
            position[1]+=25*seconds
        elif seconds>0 and not north_works:
            pass
        else:
            direction=1 if seconds>0 else -1
            if direction!=last_direction:
                slack=2.
                last_direction=direction
            travel=max(0.,abs(seconds)-slack)
            slack=max(0.,slack-abs(seconds))
            position[0]+=direction*30*travel
        return round(seconds*1000)

    async def measure():
        nonlocal calls
        calls+=1
        # Modest RA drift during DEC, as seen with an OAG.
        shift=position+np.array([0.,calls*.12])
        stars=[{"x":float(x),"y":float(y),"snr":40.} for x,y in origins+shift]
        return stars

    monkeypatch.setattr(guide,"pulse",pulse)
    monkeypatch.setattr(guide,"store_matrix",lambda matrix:setattr(guide,"matrix",matrix))
    asyncio.run(guide.calibrate(measure))
    assert guide.calibration_status["saved"]
    assert guide.matrix[0,1]==pytest.approx(30,abs=2)
    assert abs(guide.matrix[1,1])<1
    assert max(abs(seconds) for axis,seconds in pulses if axis==1)<.4
    if not north_works:
        assert any(axis==1 and seconds<0 for axis,seconds in pulses)


def test_dec_flip_profile_setting_is_persistent_and_only_applies_on_other_pier(tmp_path,monkeypatch):
    import json
    from astroapp.database import connection,migrate
    monkeypatch.setenv("ASTROAPP_DB",str(tmp_path/"flip.sqlite"))
    migrate()
    settings=guiding.GuideProfile(name="OAG",camera=21,mount=3,focal_length=1448.816)
    context={"camera":"camera","mount":"mount","focal_length":1448.816,"binning":1,
             "pier":0,"rate":.5,"declination":0}
    with connection() as db:
        db.execute("INSERT INTO guide_profiles VALUES(1,?,?,?,?,?)",
                   (settings.name,settings.camera,settings.mount,settings.model_dump_json(),0.))
        db.execute("INSERT INTO guide_calibrations VALUES(1,?,?,0)",
                   (json.dumps(context),json.dumps([[10,0],[0,20]])))
    guide=guiding.Guider()
    guide.ident=1
    guide.profile=settings
    guide.context=context
    assert guide.saved_matrix()==pytest.approx(np.array([[10,0],[0,20]]))
    guide.context={**context,"pier":1}
    assert guide.saved_matrix()==pytest.approx(np.array([[-10,0],[0,-20]]))
    asyncio.run(guiding.meridian_settings(guiding.MeridianSettings(profile=1,reverse_dec_after_flip=False)))
    with connection() as db:
        guide.profile=guiding.GuideProfile.model_validate_json(db.execute("SELECT settings FROM guide_profiles WHERE id=1").fetchone()[0])
    assert not guide.profile.reverse_dec_after_flip
    assert guide.saved_matrix()==pytest.approx(np.array([[-10,0],[0,20]]))
    guide.context=context
    assert guide.saved_matrix()==pytest.approx(np.array([[10,0],[0,20]]))


@pytest.mark.parametrize("rotated",[False,True])
def test_live_calibration_check_detects_rotated_oag(monkeypatch,rotated):
    guide=guiding.Guider()
    guide.profile=guiding.GuideProfile(name="OAG",camera=1,mount=2,focal_length=450)
    guide.matrix=np.array([[0,-2.8],[2.7,0]])
    actual=np.array([[-2.8,-.14],[-.5,-2.2]]) if rotated else guide.matrix
    original=[{"x":60.+i*35,"y":65.+i*27,"snr":40.,"hfd":3.} for i in range(4)]
    guide.star_set=guiding.GuideStarSet(original)
    position=np.zeros(2)
    pulses=[]
    async def pulse(axis,seconds):
        pulses.append((axis,seconds))
        position[:]+=actual[:,axis]*seconds
        return round(seconds*1000)
    async def measure():
        return [dict(star,x=star["x"]+position[0],y=star["y"]+position[1]) for star in original]
    monkeypatch.setattr(guide,"pulse",pulse)
    if rotated:
        with pytest.raises(ValueError,match="does not match RA response"):
            asyncio.run(guide.verify_calibration(measure,np.zeros(2)))
        assert not guide.calibration_verified
        assert len(pulses)==2
    else:
        asyncio.run(guide.verify_calibration(measure,np.zeros(2)))
        assert guide.calibration_verified
        assert len(pulses)==4
    assert np.linalg.norm(position)<.005


def test_runaway_guiding_stops_before_another_pulse(monkeypatch):
    guide=guiding.Guider()
    guide.profile=guiding.GuideProfile(name="Watchdog",camera=1,mount=2,focal_length=450)
    guide.matrix=np.eye(2)*3
    guide.scale=2
    pulses=[]
    async def pulse(axis,seconds):
        pulses.append(seconds)
        return round(seconds*1000)
    monkeypatch.setattr(guide,"pulse",pulse)
    for n in range(3):
        asyncio.run(guide.correct(np.array([6.+n,0.]),1.+n,50))
    with pytest.raises(ValueError,match="increased the error"):
        asyncio.run(guide.correct(np.array([9.,0.]),4.,50))
    assert len(pulses)==6


def test_guide_loss_stops_at_thirty_minutes(monkeypatch):
    guide = guiding.Guider()
    guide.profile = guiding.GuideProfile(name="Test", camera=8, mount=2, focal_length=450)
    guide.session_id = 68
    events = []
    actions = []
    monkeypatch.setattr(guide, "log_event", lambda event, detail: events.append(event))
    monkeypatch.setattr(guiding.acquisition.coordinator, "request_cloud_home", lambda *args: actions.append(args))
    assert not guide.missing_stars(100, timeout=True)
    assert guide.tracking_only
    assert not guide.missing_stars(1899.99)
    assert not actions
    assert guide.missing_stars(1900)
    assert events == ["star_loss", "cloud_timeout"]
    assert actions == [(2, 68, guide.error)]
