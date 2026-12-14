import pytest
from astroapp.calculations import telescope, sampling, guiding


def test_optical_calculations():
    result = telescope(140, 980)
    assert result["focal_ratio"] == 7
    assert result["dawes_arcsec"] == pytest.approx(116 / 140)
    assert result["visual_limiting_magnitude"] == pytest.approx(13.430640, abs=1e-5)
    assert sampling(3.76, 980, 1, 1, 2.5)["image_scale_arcsec_px"] == pytest.approx(206.265 * 3.76 / 980)
    assert guiding(1, 3.75, 200, 5, 1)["minimum_guide_focal_mm"] == pytest.approx(206.265 * 3.75 / 5)


def test_rejects_nonpositive_inputs():
    with pytest.raises(ValueError): telescope(0, 100)
    with pytest.raises(ValueError): sampling(0, 100, 1, 1, 2)


def test_field_of_view_and_exposure_model():
    from astroapp.calculations import field_of_view, exposure_estimate
    fov = field_of_view(36, 24, 1000)
    assert fov["diagonal_deg"] > fov["width_deg"] > fov["height_deg"] > 0
    result = exposure_estimate(10, 2, 0.1, 3, 10, 60, 1000, 5, 10)
    assert result["background_limited_min_s"] == 45
    assert result["exposure_count"] == 15
    assert result["integration_s"] == 900
    assert result["estimated_snr"] > 0
    with pytest.raises(ValueError):
        exposure_estimate(10, 2, 0, 3, 10, 60, 20, 5, 10)


def test_measured_background_removes_pedestal_and_dark_current():
    from astroapp.calculations import measured_background
    result = measured_background(background_adu=310, saturation=.03, exposure_s=10,
                                 bias_adu=100, electrons_per_adu=.5, dark_e_per_pixel_s=.5,
                                 read_noise_e=4, factor=10, max_exposure_s=12)
    assert result["sky_electrons_per_pixel_second"] == 10
    assert result["read_noise_threshold_seconds"] == 16
    assert result["threshold_within_limit"] is False
