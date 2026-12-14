"""Linear image measurements on a bounded central field at native sampling."""
import warnings
import numpy as np
from astropy.stats import sigma_clipped_stats
from astropy.utils.exceptions import AstropyUserWarning
from photutils.detection import DAOStarFinder


def analyze(pixels, max_adu):
    height, width = pixels.shape[:2]
    margin_y, margin_x = max(0, (height-1500)//2), max(0, (width-1500)//2)
    region = pixels[margin_y:height-margin_y, margin_x:width-margin_x].astype("float32")
    if region.ndim == 3:
        luminance = region.mean(axis=-1)
        saturated = region.max(axis=-1) >= max_adu
    else:
        luminance = region
        saturated = region >= max_adu
    _, background, noise = sigma_clipped_stats(luminance, sigma=3, maxiters=5)
    statistics = {"measurement_width_px": luminance.shape[1], "measurement_height_px": luminance.shape[0],
                  "background_adu": float(background) if np.isfinite(background) else None,
                  "background_noise_adu": float(noise) if np.isfinite(noise) else None,
                  "saturated_percent": float(np.count_nonzero(pixels >= max_adu)*100/pixels.size),
                  "star_count": 0, "median_hfr_px": None, "median_fwhm_px": None, "median_eccentricity": None}
    if min(luminance.shape) < 21 or not np.isfinite(noise) or noise <= 0:
        return statistics
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", AstropyUserWarning)
        stars = DAOStarFinder(threshold=6*noise, fwhm=3, n_brightest=150, exclude_border=True)(
            luminance-background, mask=~np.isfinite(luminance))
    if stars is None:
        return statistics
    hfr, fwhm, eccentricity = [], [], []
    shape = luminance.shape
    for star in stars:
        x, y = int(round(star["x_centroid"])), int(round(star["y_centroid"]))
        if x < 6 or y < 6 or x >= shape[1]-6 or y >= shape[0]-6 or saturated[y-6:y+7, x-6:x+7].any():
            continue
        sample = luminance[y-6:y+7, x-6:x+7] - background
        sample = np.where(np.isfinite(sample) & (sample > noise), sample, 0)
        flux = sample.sum()
        if flux <= 0:
            continue
        yy, xx = np.mgrid[-6:7, -6:7]
        xx = xx - (xx*sample).sum()/flux
        yy = yy - (yy*sample).sum()/flux
        radius = np.hypot(xx, yy).ravel()
        order = np.argsort(radius)
        half = np.interp(flux/2, np.cumsum(sample.ravel()[order]), radius[order])
        var_x, var_y = (xx*xx*sample).sum()/flux, (yy*yy*sample).sum()/flux
        covariance = (xx*yy*sample).sum()/flux
        minor, major = np.linalg.eigvalsh([[var_x,covariance],[covariance,var_y]])
        if minor < .25 or not .5 <= half <= 5:
            continue
        hfr.append(half)
        fwhm.append(2*np.sqrt(np.log(2)*(var_x+var_y)))
        eccentricity.append(np.sqrt(max(0, 1-minor/major)))
    if hfr:
        statistics.update(star_count=len(hfr), median_hfr_px=float(np.median(hfr)),
                          median_fwhm_px=float(np.median(fwhm)), median_eccentricity=float(np.median(eccentricity)))
    return statistics
