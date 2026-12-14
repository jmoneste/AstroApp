import math


def telescope(aperture_mm: float, focal_length_mm: float):
    if aperture_mm <= 0 or focal_length_mm <= 0:
        raise ValueError("Aperture and focal length must be positive")
    return {"focal_ratio": focal_length_mm / aperture_mm, "dawes_arcsec": 116 / aperture_mm, "rayleigh_arcsec": 138 / aperture_mm, "visual_limiting_magnitude": 7.7 + 5 * math.log10(aperture_mm / 10)}


def sampling(pixel_um: float, focal_mm: float, binning: int, multiplier: float, fwhm_arcsec: float):
    if min(pixel_um, focal_mm, binning, multiplier, fwhm_arcsec) <= 0:
        raise ValueError("All inputs must be positive")
    scale = 206.265 * pixel_um * binning / (focal_mm * multiplier)
    ratio = fwhm_arcsec / scale
    return {"image_scale_arcsec_px": scale, "pixels_per_fwhm": ratio, "classification": "undersampled" if ratio < 2 else "suitable" if ratio <= 3 else "oversampled"}


def guiding(main_scale: float, guide_pixel_um: float, guide_focal_mm: float, maximum_ratio: float, binning: int):
    if min(main_scale, guide_pixel_um, guide_focal_mm, maximum_ratio, binning) <= 0:
        raise ValueError("All inputs must be positive")
    guide_scale = 206.265 * guide_pixel_um * binning / guide_focal_mm
    return {"guide_scale_arcsec_px": guide_scale, "guide_to_main_ratio": guide_scale / main_scale, "minimum_guide_focal_mm": 206.265 * guide_pixel_um * binning / (main_scale * maximum_ratio)}


def field_of_view(sensor_width_mm: float, sensor_height_mm: float, focal_mm: float):
    if min(sensor_width_mm, sensor_height_mm, focal_mm) <= 0:
        raise ValueError("All dimensions must be positive")
    def angle(size):
        return math.degrees(2 * math.atan(size / (2 * focal_mm)))
    return {"width_deg": angle(sensor_width_mm), "height_deg": angle(sensor_height_mm), "diagonal_deg": angle(math.hypot(sensor_width_mm, sensor_height_mm))}


def exposure_estimate(source_e_per_s: float, background_e_per_pixel_s: float, dark_e_per_pixel_s: float, read_noise_e: float, n_pix: int, exposure_s: float, total_s: float, overhead_s: float, factor: float):
    if source_e_per_s <= 0 or background_e_per_pixel_s <= 0 or read_noise_e <= 0 or exposure_s <= 0 or total_s <= 0 or n_pix <= 0 or factor <= 0 or dark_e_per_pixel_s < 0 or overhead_s < 0:
        raise ValueError("Invalid exposure model inputs")
    count = math.floor(total_s / (exposure_s + overhead_s))
    if count < 1:
        raise ValueError("Total time is too short for one exposure and its overhead")
    variance = count * (source_e_per_s * exposure_s + n_pix * ((background_e_per_pixel_s + dark_e_per_pixel_s) * exposure_s + read_noise_e ** 2))
    return {"background_limited_min_s": factor * read_noise_e ** 2 / background_e_per_pixel_s, "exposure_count": count, "integration_s": count * exposure_s, "estimated_snr": count * source_e_per_s * exposure_s / math.sqrt(variance)}


def measured_background(*, background_adu, saturation, exposure_s, bias_adu,
                        electrons_per_adu, dark_e_per_pixel_s, read_noise_e,
                        factor, max_exposure_s):
    if background_adu is None or exposure_s <= 0:
        raise ValueError("The frame does not have a usable background measurement")
    electron_rate = (background_adu - bias_adu) * electrons_per_adu / exposure_s
    sky_rate = electron_rate - dark_e_per_pixel_s
    if sky_rate <= 0:
        raise ValueError("The measured background does not exceed the supplied pedestal and dark current")
    minimum = factor * read_noise_e**2 / sky_rate
    return {"background_adu": background_adu, "sky_electrons_per_pixel_second": sky_rate,
            "saturated_pixel_percent_in_reference": saturation, "read_noise_threshold_seconds": minimum,
            "user_exposure_limit_seconds": max_exposure_s, "threshold_within_limit": minimum <= max_exposure_s}
