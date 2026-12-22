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
    """Per-axis guide algorithms following PHD2's behaviour.

    Inputs are errors in seconds of guide pulse; ``minimum`` is the min-move
    converted to the same unit. The return value is the pulse to send."""

    def __init__(self):
        self.history = deque(maxlen=600)
        self.previous = 0.
        self.sign = 0
        self.streak = 0
        # ResistSwitch state (PHD2 keeps a short history and a current side).
        self.resist_history = deque(maxlen=10)
        self.side = 0

    def resist(self, error, minimum, fast_switch=True):
        """PHD2 ResistSwitch: reverse only after compelling evidence.

        A direction change needs three consecutive deflections in the new
        direction that are not shrinking; a deflection larger than three times
        min-move switches at once when fast switch is enabled."""
        self.resist_history.append(error)
        if abs(error) < minimum:
            return False
        sign = int(np.sign(error))
        if sign == self.side:
            return True
        if fast_switch and abs(error) > 3*minimum:
            self.side = sign
            self.resist_history.clear()
            self.resist_history.append(error)
            return True
        recent = list(self.resist_history)[-3:]
        if len(recent) < 3 or any(abs(value) < minimum or int(np.sign(value)) != sign for value in recent):
            return False
        if abs(recent[-1]) < abs(recent[0]):
            return False
        self.side = sign
        return True

    def correction(self, error, now, algorithm, aggression, minimum, period, horizon, maximum,
                   hysteresis=.1, fast_switch=True):
        self.history.append((now, error))
        sign = int(np.sign(error))
        self.streak = self.streak+1 if sign==self.sign else 1
        self.sign = sign
        if algorithm=="resist":
            if not self.resist(error, minimum, fast_switch):
                return 0.
            return float(np.clip(-error*aggression, -maximum, maximum))
        if abs(error)<minimum:
            return 0.
        if algorithm=="hysteresis":
            # PHD2: move = ((1-h)*input + h*lastMove) * aggression; lastMove = move
            move = ((1-hysteresis)*error + hysteresis*self.previous)*aggression
            self.previous = float(move)
            return float(np.clip(-move, -maximum, maximum))
        estimate = error
        if algorithm=="lowpass":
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


# PHD2 calibration defaults (calstep_dialog): travel 25 px in about 12 steps,
# never fewer than 6, Dec limited to 60 degrees, pulses rounded up to 50 ms.
CALIBRATION_DISTANCE = 25
CALIBRATION_STEPS = 12
CALIBRATION_MIN_STEPS = 6
CALIBRATION_MAX_STEPS = 60
MAX_CALIBRATION_DECLINATION = 60


def phd2_calibration_step(scale, guide_rate, declination=0., distance=CALIBRATION_DISTANCE,
                          steps=CALIBRATION_STEPS):
    """Calibration pulse in ms exactly as PHD2's calibration step calculator.

    ``scale`` is arcsec per (binned) guide pixel, ``guide_rate`` the mount's
    guide speed as a fraction of sidereal."""
    if not all(np.isfinite(value) and value > 0 for value in (scale, guide_rate)):
        raise ValueError("Calibration requires a positive guide image scale and mount guide rate")
    declination = min(abs(float(declination or 0)), MAX_CALIBRATION_DECLINATION)
    total = distance*scale/(15.0*guide_rate)
    pulse = total/steps*1000
    maximum = total/CALIBRATION_MIN_STEPS*1000
    pulse = min(maximum, pulse/np.cos(np.radians(declination)))
    return int(np.ceil(pulse/50.0)*50)


class GuideStarSet:
    """PHD2-style multi-star lock.

    One primary star defines the lock. Up to eight secondary stars are kept
    ready: when they agree with the primary they refine its measurement, and
    if the primary is lost the best secondary is promoted without moving the
    lock position (all reference positions share the same zero shift)."""

    MAXIMUM = 9
    PROMOTE_AFTER = 2
    DROP_AFTER = 6

    def __init__(self, stars, primary=None, *, edge=(0, 0), search_radius=15):
        if not stars:
            raise ValueError("No guide stars available")
        primary = primary or stars[0]
        self.stars = [self._entry(primary)]
        self.search_radius = search_radius
        for star in stars:
            if star is primary or len(self.stars) >= self.MAXIMUM:
                continue
            if all(np.hypot(star["x"]-item["x"], star["y"]-item["y"]) > 2*max(4, star.get("hfd", 3)) for item in self.stars):
                self.stars.append(self._entry(star))
        self.primary_lost = 0
        self.promotions = 0
        self.last_used = 0

    @staticmethod
    def _entry(star, shift=(0., 0.)):
        return {"x": float(star["x"]-shift[0]), "y": float(star["y"]-shift[1]), "snr": float(star.get("snr", 10)),
                "hfd": float(star.get("hfd", 3)), "lost": 0}

    @property
    def primary(self):
        return self.stars[0]

    def positions(self, shift):
        return [{"x": star["x"]+float(shift[0]), "y": star["y"]+float(shift[1]),
                 "primary": index == 0, "lost": star["lost"] > 0} for index, star in enumerate(self.stars)]

    def update(self, detections, prediction, radius):
        """Return (shift or None, event or None) for a new frame."""
        prediction = np.asarray(prediction, dtype=float)
        if not detections:
            for star in self.stars:
                star["lost"] += 1
            return None, None
        found = np.array([(star["x"], star["y"]) for star in detections])
        pairs = []
        for index, star in enumerate(self.stars):
            expected = np.array([star["x"], star["y"]])+prediction
            distances = np.linalg.norm(found-expected, axis=1)
            for detection in np.flatnonzero(distances <= radius):
                pairs.append((distances[detection], index, int(detection)))
        matched, used = {}, set()
        for _, index, detection in sorted(pairs):
            if index in matched or detection in used:
                continue
            reference = self.stars[index]
            # A sudden collapse in SNR means the wrong object or a cloud.
            if detections[detection]["snr"] < .25*reference["snr"]:
                continue
            matched[index] = found[detection]-[reference["x"], reference["y"]]
            used.add(detection)
        if not matched:
            for star in self.stars:
                star["lost"] += 1
            self.last_used = 0
            return None, None

        # Use the field consensus before weighting by brightness. A bright
        # primary can be misidentified while several backups agree, and must
        # not pull the lock away from the measured translation.
        offsets = np.array(list(matched.values()))
        anchor = np.median(offsets, axis=0)
        deviation = np.linalg.norm(offsets-anchor, axis=1)
        widths = [self.stars[index]["hfd"] for index in matched]
        limit = max(1.5, min(3., .6*float(np.median(widths))))
        tolerance = max(.75, min(limit, 3*float(np.median(deviation))))
        agree = deviation <= tolerance
        if len(offsets) == 2 and np.linalg.norm(offsets[0]-offsets[1]) > 2*limit:
            distances = np.linalg.norm(offsets-prediction, axis=1)
            nearest = int(np.argmin(distances))
            agree[:] = False
            if distances[nearest] <= limit:
                agree[nearest] = True
        if not agree.any() or (len(offsets)>=3 and agree.sum() <= len(offsets)//2):
            self.last_used = 0
            return None, None
        matched = {index:offset for (index,offset),accepted in zip(matched.items(),agree) if accepted}
        weights = np.array([self.stars[index]["snr"] for index in matched])
        weights = np.minimum(weights, 3*float(np.median(weights)))
        shift = np.average(np.array(list(matched.values())),axis=0,weights=weights)
        for index, star in enumerate(self.stars):
            star["lost"] = 0 if index in matched else star["lost"]+1
        event = None
        if 0 in matched:
            self.primary_lost = 0
        else:
            self.primary_lost += 1
            if self.primary_lost >= self.PROMOTE_AFTER:
                best = max(matched,key=lambda index:self.stars[index]["snr"])
                self.stars[0], self.stars[best] = self.stars[best], self.stars[0]
                self.primary_lost = 0
                self.promotions += 1
                event = "Primary guide star lost or disagreed with the field; promoted a backup star"
        self.last_used = len(matched)
        self._maintain(detections, used, shift)
        return shift, event

    def _maintain(self, detections, used, shift):
        keep = [self.stars[0]]+[star for star in self.stars[1:] if star["lost"] < self.DROP_AFTER]
        self.stars = keep
        if len(self.stars) >= self.MAXIMUM:
            return
        minimum = max(8., .1*self.primary["snr"])
        for index, star in enumerate(detections):
            if len(self.stars) >= self.MAXIMUM:
                break
            if index in used or star["snr"] < minimum:
                continue
            origin = (star["x"]-shift[0], star["y"]-shift[1])
            if all(np.hypot(origin[0]-item["x"], origin[1]-item["y"]) > 2*max(4, star.get("hfd", 3)) for item in self.stars):
                self.stars.append(self._entry(star, shift))


def select_primary(stars, width, height, search_radius, selection=None):
    """PHD2-like star choice: the user's click, else a bright isolated star
    well inside the frame."""
    if not stars:
        raise ValueError("No guide stars detected")
    if selection is not None:
        x, y = selection
        closest = min(stars, key=lambda star: np.hypot(star["x"]-x, star["y"]-y))
        if np.hypot(closest["x"]-x, closest["y"]-y) > search_radius:
            raise ValueError("The selected guide star was not found")
        return closest
    margin = max(search_radius, 16)
    def isolated(star):
        return all(other is star or np.hypot(other["x"]-star["x"], other["y"]-star["y"]) > 2*search_radius
                   for other in stars)
    def inside(star):
        return margin <= star["x"] <= width-1-margin and margin <= star["y"] <= height-1-margin
    for candidates in ([star for star in stars if inside(star) and isolated(star)],
                       [star for star in stars if inside(star)], stars):
        if candidates:
            return max(candidates, key=lambda star: star["snr"])
