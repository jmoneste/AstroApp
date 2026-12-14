import numpy as np
from astroapp.quality import analyze


def test_linear_measurements_of_gaussian_star():
    rng = np.random.default_rng(93)
    y, x = np.mgrid[0:120,0:120]
    pixels = 400 + rng.normal(0,2,x.shape) + 1000*np.exp(-((x-53.2)**2 + (y-56.5)**2)/(2*1.5**2))
    metrics = analyze(pixels, 4095)
    assert metrics["star_count"] == 1
    assert abs(metrics["background_adu"]-400)<.1
    assert 3 < metrics["median_fwhm_px"] < 4
    assert metrics["saturated_percent"] == 0
