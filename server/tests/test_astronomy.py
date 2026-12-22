from datetime import datetime, timezone
import numpy as np
import pytest

from astroapp.astronomy import Mosaic, Visibility, mosaic, visibility


def test_mosaic_wrap_rotation_and_order():
    data = Mosaic(ra=359.9, dec=80, columns=3, rows=3, fov_x=1.5, fov_y=2, rotation=35)
    panels = mosaic(data)
    assert (panels[3]["row"], panels[3]["column"]) == (2, 3)
    assert abs(panels[4]["ra"] - data.ra) < 1e-8
    assert abs(panels[4]["dec"] - data.dec) < 1e-8
    assert any(panel["ra"] < 30 for panel in panels)
    assert all(0 <= ra < 360 for panel in panels for ra, _ in panel["corners"])


def test_high_northern_site_visibility():
    points = visibility(Visibility(ra=0, dec=89, latitude=62, longitude=-20,
                                   start=datetime(2025, 12, 6, tzinfo=timezone.utc)))
    assert len(points) == 97
    assert all(60 < point["altitude"] < 64 for point in points)
    assert any(point["astronomical_darkness"] for point in points)


def test_three_direction_polar_fit():
    import astropy.units as u
    from astropy.coordinates import AltAz, EarthLocation, SkyCoord
    from astropy.time import Time
    from datetime import timedelta
    from astroapp.astronomy import PolarAlignment, PolarSample, polar_alignment

    for latitude in (32, -31):
        location = EarthLocation.from_geodetic(-85*u.deg, latitude*u.deg)
        first = datetime(2025, 12, 6, tzinfo=timezone.utc)
        axis = SkyCoord(az=(2 if latitude > 0 else 182)*u.deg, alt=(abs(latitude)+1)*u.deg,
                        frame=AltAz(location=location, obstime=Time(first)))
        directions = axis.directional_offset_by([0, 25, 50]*u.deg, 45*u.deg)
        samples = []
        for index, direction in enumerate(directions):
            stamp = first + timedelta(minutes=index*3)
            local = SkyCoord(az=direction.az, alt=direction.alt,
                             frame=AltAz(location=location, obstime=Time(stamp)))
            samples.append(PolarSample(ra=local.icrs.ra.deg, dec=local.icrs.dec.deg, observed_at=stamp))
        aligned = polar_alignment(PolarAlignment(samples=samples, latitude=latitude, longitude=-85))
        assert abs(aligned["increase_altitude_deg"] + 1) < 1e-5
        assert abs(aligned["clockwise_azimuth_adjustment_deg"] + 2) < 1e-5


def test_offline_solver_reference(tmp_path, monkeypatch):
    import json
    import os
    import shutil
    import time
    from pathlib import Path
    import pytest
    from fastapi.testclient import TestClient
    from astroapp.database import connection
    from astroapp.main import app
    from astroapp.security import initialize_admin

    source = os.environ.get("ASTROAPP_TEST_SOLVER_REFERENCE")
    if not source:
        pytest.skip("Opt in with the Astrometry.net apod4 reference converted to FITS")
    monkeypatch.setenv("ASTROAPP_DB", str(tmp_path / "test.sqlite3"))
    monkeypatch.setenv("ASTROAPP_DATA", str(tmp_path))
    (tmp_path / "images").mkdir()
    shutil.copyfile(Path(source), tmp_path / "images" / "apod4.fits")
    with TestClient(app) as client:
        initialize_admin("solver-test-password")
        client.post("/api/login", json={"password":"solver-test-password"})
        with connection() as db:
            db.execute("UPDATE servers SET name='Fixture' WHERE id=1")
            db.execute("INSERT INTO acquisition_jobs VALUES('reference',1,0,'fixture','apod4',?,0,'COMPLETED',NULL,NULL,0)",
                       (json.dumps({"groups":[{"count":1}]}),))
            db.execute("INSERT INTO exposure_records VALUES('reference',1,'apod4.fits','apod4.jpg',?,?)",
                       (json.dumps({"DATE-OBS":"2025-01-01T00:00:00+00:00"}),time.time()))
        reply = client.post("/api/astronomy/solve", json={"job":"reference","sequence":1,"timeout":30})
        assert reply.status_code == 200, reply.text
        solved = reply.json()
        assert abs(solved["ra_icrs_deg"] - 187.1776) < 0.02
        assert abs(solved["dec_icrs_deg"] - 56.7123) < 0.02
        assert solved["parity"] == "negative"
        assert client.get("/api/astronomy/solutions").json()[0]["job"] == "reference"


def test_mosaic_rotation_measures_positive_y_east_of_north():
    import numpy as np
    panel=mosaic(Mosaic(ra=0,dec=45,rows=1,columns=1,fov_x=2,fov_y=1,rotation=90))[0]
    corners=np.asarray(panel["plane_corners"])
    east,north=corners[3]-corners[0]
    assert east>0 and abs(north)<1e-9


def test_nina_cache_uses_hours_and_crosses_zero_ra(tmp_path,monkeypatch):
    from astroapp import nina_cache
    from PIL import Image

    monkeypatch.setattr(nina_cache,"directory",lambda:tmp_path)
    (tmp_path/"CacheInfo.xml").write_text('''<ImageCacheInfo>
      <Image RA="23.9" Dec="-42" FoVW="300" FoVH="300" Rotation="0"
             FileName="fixture.jpg" Source="Hips2FitsSurvey"/>
    </ImageCacheInfo>''')
    Image.new("RGB",(200,200),(14,70,130)).save(tmp_path/"fixture.jpg")
    tiles=nina_cache.tiles_at(tmp_path)
    assert abs(tiles[0][0]-358.5)<.001
    assert nina_cache.render(.1,-42,1,size=48).startswith(b"\xff\xd8")
    assert nina_cache.render(23.9,-42,1,size=48) is None


def test_polar_refinement_tracks_axis_despite_ra_rotation():
    import pytest
    from datetime import datetime,timezone
    import astropy.units as u
    import numpy as np
    from astropy.coordinates import AltAz, SkyCoord, EarthLocation
    from astropy.time import Time
    from scipy.spatial.transform import Rotation
    from astroapp.polar_refinement import PolarReference,SolvedPose,axis_direction,horizontal_basis,refinement

    reference = SolvedPose(ra=80,dec=30,angle=65,parity="positive",observed_at="2026-12-08T05:00:00Z")
    baseline=PolarReference(latitude=10,longitude=-84,elevation=0,axis_altitude_deg=9,axis_azimuth_deg=2,
                            reference=reference,camera=1,server_id=1)
    site=EarthLocation.from_geodetic(-84*u.deg,10*u.deg)
    axis=axis_direction(9,2)
    mount_ra=Rotation.from_rotvec(axis*.21).as_matrix()
    azi=Rotation.from_euler("z",-1.2,degrees=True).as_matrix()
    hinge=np.array([np.sin(np.radians(2)),-np.cos(np.radians(2)),0])
    alt=Rotation.from_rotvec(hinge*np.radians(.7)).as_matrix()
    final=azi@alt@mount_ra@horizontal_basis(reference,site)
    stamp=datetime(2026,12,8,5,48,tzinfo=timezone.utc)
    horizontal=AltAz(obstime=Time(stamp),location=site)
    dot=final[:,0]
    edge=np.cos(np.radians(.05))*dot+np.sin(np.radians(.05))*final[:,1]
    pointing,y=SkyCoord(x=[dot[0],edge[0]],y=[dot[1],edge[1]],z=[dot[2],edge[2]],
                        representation_type="cartesian",frame=horizontal).icrs
    latest=SolvedPose(ra=pointing.spherical.lon.deg,dec=pointing.spherical.lat.deg,
        angle=pointing.position_angle(y).deg,parity="positive",observed_at=stamp)
    result=refinement(baseline,latest)
    assert result["increase_altitude_deg"]==pytest.approx(.3,abs=.0001)
    assert result["clockwise_azimuth_adjustment_deg"]==pytest.approx(-.8,abs=.0001)


def test_target_field_fill_uses_area_with_frame_clipping():
    from astroapp.astronomy import TargetField, target_field_fill

    square = TargetField(width_deg=1, height_deg=1)
    assert target_field_fill(60, 60, square) == pytest.approx(np.pi / 4)
    assert target_field_fill(30, 30, square) < .5
    assert target_field_fill(180, 180, square) == pytest.approx(1)
    assert target_field_fill(120, None, square) == 0
    wide = TargetField(width_deg=2, height_deg=1)
    assert target_field_fill(120, 60, wide) == pytest.approx(np.pi / 4)


def test_comet_ephemeris_interpolates_ra_wrap_and_offsets_sidereal():
    from datetime import datetime, timezone
    import math
    import pytest
    from astroapp.comets import parse_ephemeris, rates

    ephemeris = parse_ephemeris("""
$$SOE
 2026-Dec-13 00:00,N,m,359.9,60,1800,-360,
 2026-Dec-13 00:02,N,m,0.1,60,1800,-360,
$$EOE
""")
    position = ephemeris.at(datetime(2026,12,13,0,1,tzinfo=timezone.utc))
    assert math.isclose(position[0],0,abs_tol=1e-8)
    assert rates(position) == pytest.approx((14.041067, -.1))


def test_full_comet_designation_and_manual_mode():
    from pydantic import ValidationError
    import pytest
    from astroapp.comets import CometTracking, designation_id, parse_ephemeris

    assert designation_id("29P/Schwassmann-Wachmann") == "29P"
    assert designation_id("29P/Schwassmann-Wachmann 1") == "29P"
    assert designation_id("C/2023 A3 (Tsuchinshan–ATLAS)") == "C/2023 A3"
    assert CometTracking(manual=True).mode == "stars"
    with pytest.raises(ValidationError, match="needs motion rates"):
        CometTracking(manual=True, mode="comet")
    sample = """Target body name: 29P/Schwassmann-Wachmann 1      {source: JPL}
$$SOE
 2026-Dec-13 00:00,N,m,10.1,10,10,10,
 2026-Dec-13 00:01,N,m,10.2,10,10,10,
$$EOE"""
    assert parse_ephemeris(sample).name == "29P/Schwassmann-Wachmann 1"


def test_narrowband_source_extraction_rejects_isolated_hot_pixels(tmp_path):
    from astropy.io import fits
    from astroapp.astronomy import narrowband_source_list

    rng = np.random.default_rng(17)
    image = rng.normal(400, 20, (256, 256))
    image[::2, 1::2] += 35
    image[1::2, ::2] += 35
    yy, xx = np.mgrid[:256, :256]
    stars = [(x,y) for y in (40, 100, 170) for x in (45, 115, 190)]
    for x, y in stars:
        image += 300*np.exp(-((xx-x)**2 + (yy-y)**2)/8)
    image[220, 220] = 60000
    source, destination = tmp_path/"input.fits", tmp_path/"stars.xyls"
    fits.writeto(source, image.astype(np.float32), fits.Header({"BAYERPAT":"RGGB"}))
    width, height, count = narrowband_source_list(source, destination)
    assert (width,height) == (256,256)
    assert count >= len(stars)
    points = fits.getdata(destination)
    for x, y in stars:
        assert np.min(np.hypot(points["X"]-x-1, points["Y"]-y-1)) < 1
    assert np.min(np.hypot(points["X"]-221, points["Y"]-221)) > 5
