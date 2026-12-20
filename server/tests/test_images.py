import io
import numpy as np
import pytest
from PIL import Image
from astropy.io import fits
from astroapp.images import write_fits_atomic, jpeg_preview


def test_fits_unsigned_data_survives_and_cannot_overwrite(tmp_path):
    pixels = np.array([[0, 32768, 65535], [1, 2, 3]], dtype=np.uint16)
    destination = tmp_path / "capture.fits"
    write_fits_atomic(destination, pixels, {"EXPTIME": 2.0})
    with fits.open(destination, uint=True) as hdus:
        np.testing.assert_array_equal(hdus[0].data, pixels)
        assert hdus[0].header["EXPTIME"] == 2.0
    with pytest.raises(FileExistsError):
        write_fits_atomic(destination, pixels, {})
    assert not list(tmp_path.glob(".astroapp-*"))


def test_preview_is_separate_and_preserves_aspect_ratio():
    pixels = np.arange(20000, dtype=np.uint16).reshape(100, 200)
    original = pixels.copy()
    with Image.open(io.BytesIO(jpeg_preview(pixels, 80, 80))) as result:
        assert result.format == "JPEG"
        assert result.size == (80, 40)
    np.testing.assert_array_equal(pixels, original)


def test_bayer_offsets_and_debayer_channels():
    from astroapp.images import bayer_at_origin, debayer
    assert bayer_at_origin(0,0,1,0) == "GRBG"
    assert bayer_at_origin(1,1,0,0) == "BGGR"
    sensor = np.tile([[90,40],[40,5]], (4,5)).astype(np.uint16)
    rgb = debayer(sensor, "RGGB")
    assert rgb.shape == (8,10,3)
    assert np.array_equal(rgb[2,2], [90,40,5])


def test_shared_capture_directory_and_file_modes(tmp_path):
    import stat
    from pathlib import Path
    from astroapp.acquisition import store_frame

    root = tmp_path / "Astro Captures"
    root.mkdir(mode=0o777)
    relative = Path("Object/2026-12-07/Light/frame.fits")
    store_frame(relative, np.ones((4,4), dtype=np.uint16), {}, root)
    for folder in ("Object", "Object/2026-12-07", "Object/2026-12-07/Light"):
        assert stat.S_IMODE((root / folder).stat().st_mode) == 0o777
    assert stat.S_IMODE((root / relative).stat().st_mode) == 0o666


def test_adu_histogram_counts_unstretched_pixels_and_detail():
    from astroapp.images import adu_histogram

    pixels = np.full((50, 50), 1240, dtype=np.uint16)
    pixels[0, 0] = 0
    pixels[-1, -1] = 65535
    result = adu_histogram(pixels)
    assert (result["minimum"], result["maximum"], result["pixels"]) == (0, 65535, 2500)
    assert sum(result["full"]["counts"]) == 2500
    assert sum(result["detail"]["counts"]) == 2498
    assert result["detail"]["counts"][1] == 2498


def test_covered_frame_does_not_stretch_read_noise_to_white():
    rng = np.random.default_rng(1)
    pixels = np.rint(rng.normal(159, 5, (180, 240))).astype(np.uint16)
    pixels[0, 0] = 4411
    with Image.open(io.BytesIO(jpeg_preview(pixels, max_adu=65535))) as result:
        preview = np.asarray(result)
    assert np.median(preview) < 10
    assert np.percentile(preview, 95) < 20
    assert int(pixels[0, 0]) == 4411


def test_group_capture_allows_file_and_directory_management(tmp_path):
    import os
    import stat
    from pathlib import Path
    from astroapp.acquisition import store_frame

    root = tmp_path / "images"
    root.mkdir(mode=0o2770)
    relative = Path("Dark-Library/2026-12-09/Dark/frame.fits")
    old_mask = os.umask(0o027)
    try:
        store_frame(relative, np.ones((4, 4), dtype=np.uint16), {}, root)
    finally:
        os.umask(old_mask)
    assert stat.S_IMODE((root / relative).stat().st_mode) == 0o660
    for folder in relative.parents:
        if folder != Path("."):
            assert stat.S_IMODE((root / folder).stat().st_mode) & 0o770 == 0o770


def test_auto_white_balance_corrects_green_cast_without_mutating_bayer():
    pixels = np.empty((180,240),dtype=np.uint16)
    pixels[0::2,0::2] = 9000
    pixels[0::2,1::2] = 18000
    pixels[1::2,0::2] = 18000
    pixels[1::2,1::2] = 7200
    original = pixels.copy()
    before = np.array(Image.open(io.BytesIO(jpeg_preview(pixels,bayer="RGGB",max_adu=65535))))
    after = np.array(Image.open(io.BytesIO(jpeg_preview(pixels,bayer="RGGB",max_adu=65535,white_balance=True))))
    assert np.ptp(after.mean(axis=(0,1))) < np.ptp(before.mean(axis=(0,1)))*.15
    np.testing.assert_array_equal(pixels,original)
