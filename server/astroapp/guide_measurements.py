"""Guide-star photometry, image registration and correction algorithms."""
from collections import deque

import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter


def guide_stars(pixels, maximum, *, snr_min=8, hfd_min=1.4, hfd_max=10, limit=40, aperture=6):
    data = np.asarray(pixels, dtype=np.float32)
    sample = data[::4, ::4]
    background = np.median(sample)
    noise = max(1, float(np.median(abs(sample-background)))*1.4826)
    smooth = gaussian_filter(data, .8)
    peaks = (smooth == maximum_filter(smooth, size=7)) & (smooth > background+snr_min*noise)
    margin=aperture+2
    peaks[:margin] = peaks[-margin:] = False
    peaks[:, :margin] = peaks[:, -margin:] = False
    ys, xs = np.nonzero(peaks)
    order = np.argsort(smooth[ys, xs])[::-1][:limit*4]
    stars = []
    yy, xx = np.mgrid[-aperture:aperture+1, -aperture:aperture+1]
    for i in order:
        y, x = ys[i], xs[i]
        patch = data[y-aperture:y+aperture+1, x-aperture:x+aperture+1]
        sky = np.median(np.concatenate((patch[0], patch[-1], patch[1:-1,0], patch[1:-1,-1])))
        flux = np.maximum(patch-sky-2*noise, 0)
        total = flux.sum()
        if not total or patch.max() >= maximum*.98:
            continue
        cx, cy = (flux*xx).sum()/total, (flux*yy).sum()/total
        u, v = xx-cx, yy-cy
        covariance = np.array([[(flux*u*u).sum(), (flux*u*v).sum()],
                               [(flux*u*v).sum(), (flux*v*v).sum()]])/total
        lo, hi = np.linalg.eigvalsh(covariance)
        radius = np.hypot(u, v).ravel()
        sort = radius.argsort()
        hfd = 2*radius[sort][np.searchsorted(np.cumsum(flux.ravel()[sort]), total*.5)]
        snr = total/np.sqrt(total+np.count_nonzero(flux)*noise**2)
        if hi <= 0 or lo/hi < .35 or not hfd_min <= hfd <= hfd_max or snr < snr_min:
            continue
        center_x, center_y = float(x+cx), float(y+cy)
        if any(np.hypot(center_x-star["x"], center_y-star["y"]) < aperture for star in stars):
            continue
        stars.append({"x":center_x,"y":center_y,"snr":float(snr),"hfd":float(hfd),
                      "fwhm":float(2.355*np.sqrt((lo+hi)/2)), "roundness":float(np.sqrt(lo/hi))})
    return sorted(stars, key=lambda star:star["snr"], reverse=True)[:limit]


def guide_displacement(reference, stars, prediction, radius):
    if not stars:
        return None
    actual = np.array([(star["x"], star["y"]) for star in stars])
    origins = np.array([(star["x"], star["y"]) for star in reference]).reshape(-1, 2)
    distances = np.linalg.norm(actual[None, :, :] - origins[:, None, :] - prediction, axis=2)
    candidates = sorted((distances[i, j], i, j) for i, j in np.argwhere(distances <= radius))
    shifts, used_origins, used_detections = [], set(), set()
    for _, i, j in candidates:
        if i in used_origins or j in used_detections:
            continue
        shifts.append(actual[j] - origins[i])
        used_origins.add(i)
        used_detections.add(j)
    if len(shifts) < (2 if len(reference)>2 else 1):
        return None
    offsets = np.array(shifts)
    median = np.median(offsets, axis=0)
    residual = np.linalg.norm(offsets-median, axis=1)
    accepted = offsets[residual <= max(.65, 3*np.median(residual))]
    return np.median(accepted, axis=0) if accepted.size else None


def calibration_reference(stars, width, height):
    # Both axes can move the star during calibration. Prefer equal clearance
    # in every direction to maximize the chance of retaining the same star.
    center_x, center_y = (width - 1) / 2, (height - 1) / 2
    return min(stars, key=lambda star: (
        np.hypot(star["x"] - center_x, star["y"] - center_y), -star["snr"]
    ))


def calibration_axis(samples, axis):
    times = np.array([item[0] for item in samples])
    positions = np.array([item[1] for item in samples])
    if len(times) < 3 or np.ptp(times) < .1 or np.any(np.diff(times) <= 0):
        raise ValueError(f"{axis} calibration needs three or more measured positions at increasing pulse times")

    # A tracking discontinuity or a sudden release of mechanical backlash can
    # shift the field permanently. Fit the motion on either side independently.
    dt = np.diff(times)
    increments = np.diff(positions, axis=0)
    rates = increments / dt[:, None]
    median_rate = np.median(rates, axis=0)
    deviations = np.linalg.norm(increments - dt[:, None] * median_rate, axis=1)
    threshold = max(2.5, 4 * float(np.median(deviations)))
    breaks = np.flatnonzero(deviations > threshold) + 1
    if len(breaks) > 1:
        raise ValueError(f"{axis} calibration star motion was inconsistent across multiple pulses")

    numerator = np.zeros(2)
    denominator = 0.
    span = 0.
    segments = list(zip(np.split(times, breaks), np.split(positions, breaks)))
    for segment_times, segment_pos in segments:
        centered = segment_times - segment_times.mean()
        numerator += centered @ (segment_pos - segment_pos.mean(axis=0))
        denominator += centered @ centered
        span += np.ptp(segment_times)
    if denominator <= 0:
        raise ValueError(f"{axis} calibration has no repeatable movement")
    rate = numerator / denominator
    minimum = 8 if len(breaks) else 3
    if np.linalg.norm(rate) * span < minimum:
        raise ValueError(f"{axis} calibration did not get enough repeatable star movement")
    residuals = np.concatenate([
        np.linalg.norm(pos - pos.mean(axis=0) - (t - t.mean())[:, None] * rate, axis=1)
        for t, pos in segments
    ])
    if np.median(residuals) > 2:
        raise ValueError(f"{axis} calibration star motion was inconsistent")
    return rate


def engaged_dec_samples(samples, ra_axis, minimum_travel=18):
    """Find a repeatable DEC response after backlash, removing RA drift."""
    perpendicular = np.array([-ra_axis[1], ra_axis[0]], dtype=float)
    perpendicular /= np.linalg.norm(perpendicular)
    times = np.array([sample[0] for sample in samples])
    positions = np.array([sample[1] for sample in samples])
    offsets = positions @ perpendicular
    # Use the longest consistent trailing interval. Early motion during
    # backlash is not evidence of a calibrated DEC response.
    for start in range(max(0, len(samples) - 20), len(samples) - 3):
        measured = offsets[start:]
        distance = measured[-1] - measured[0]
        if abs(distance) < minimum_travel:
            continue
        signed = np.sign(distance) * np.diff(measured)
        if signed[0] <= .5 or np.any(signed < -3) or np.count_nonzero(signed > .5) < 3:
            continue
        projected = [(t, offset * perpendicular) for t, offset in zip(times[start:], measured)]
        try:
            calibration_axis(projected, "Dec")
        except ValueError:
            continue
        return projected
    return None


def calibration_matrix(ra_samples, dec_samples):
    matrix = np.column_stack((calibration_axis(ra_samples, "RA"), calibration_axis(dec_samples, "Dec")))
    lengths = np.linalg.norm(matrix, axis=0)
    if np.any(lengths <= 0) or np.linalg.cond(matrix / lengths) > 5:
        raise ValueError("Calibration axes are too close to parallel")
    return matrix


class AxisCorrection:
    def __init__(self):
        self.history = deque(maxlen=600)
        self.previous = 0.
        self.sign = 0
        self.streak = 0

    def correction(self, error, now, algorithm, aggression, minimum, period, horizon, maximum):
        self.history.append((now, error))
        sign = int(np.sign(error))
        self.streak = self.streak+1 if sign==self.sign else 1
        self.sign = sign
        if abs(error)<minimum:
            return 0.
        estimate = error
        if algorithm=="hysteresis":
            estimate = .85*error+.15*self.previous
        elif algorithm=="resist" and self.streak<2:
            return 0.
        elif algorithm=="lowpass":
            estimate = float(np.median([point[1] for point in list(self.history)[-5:]]))
        elif algorithm=="predictive" and len(self.history)>=20 and now-self.history[0][0]>=period:
            elapsed = np.array([point[0]-now for point in self.history])
            phase = elapsed*(2*np.pi/period)
            model = np.column_stack((np.ones(len(phase)),np.sin(phase),np.cos(phase),
                                     np.sin(2*phase),np.cos(2*phase)))
            coefficients = np.linalg.lstsq(model,[point[1] for point in self.history],rcond=None)[0]
            future = horizon*2*np.pi/period
            predictive_delta = coefficients @ [0,np.sin(future),np.cos(future)-1,np.sin(2*future),np.cos(2*future)-1]
            estimate += .4*float(np.clip(predictive_delta, -maximum, maximum))
        self.previous = float(estimate)
        return float(np.clip(-estimate*aggression, -maximum, maximum))
