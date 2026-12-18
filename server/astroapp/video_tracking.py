"""Image-plane tracking for linear video frames."""
import math

import numpy as np
from scipy import ndimage, optimize, signal


class TargetLost(ValueError):
    pass


def luminance(frame):
    return frame if frame.ndim == 2 else frame.mean(axis=2)


def centroid(image, radius=None):
    # Resolved planets cover many sensor pixels. Smooth on a fraction of
    # the predicted disk radius to suppress hot pixels and point sources.
    sigma = max(1, min(5, radius / 6)) if radius else 1
    clean = ndimage.gaussian_filter(image.astype(np.float32), sigma)
    background = float(np.median(clean))
    noise = 1.4826 * float(np.median(np.abs(clean - background)))
    peak = float(clean.max())
    if peak - background < max(4, 7 * noise):
        raise TargetLost("Planet is too faint or the sky is obscured")
    mask = clean > background + max(5 * noise, .18 * (peak - background))
    labels, _ = ndimage.label(mask)
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    label = int(sizes.argmax())
    minimum_area = max(5, math.pi * radius**2 * .20) if radius else 5
    if sizes[label] < minimum_area:
        raise TargetLost("No resolved planetary disk found")
    y, x = ndimage.center_of_mass(np.maximum(clean - background, 0), labels, label)
    return float(x), float(y)


def limb_center(image, radius):
    if not math.isfinite(radius) or radius < 5:
        raise TargetLost("Enter valid optics to calculate the apparent limb radius")
    sample = max(1, int(max(image.shape) / 850))
    data = image[::sample, ::sample].astype(np.float32)
    small_radius = radius / sample
    smooth = ndimage.gaussian_filter(data, 2)
    gy, gx = np.gradient(smooth)
    edge = np.hypot(gx, gy)
    background, bright = np.percentile(smooth, (10, 99))
    cutoff = max(1., float(np.percentile(edge, 97)), float(bright - background) * .025)
    y, x = np.nonzero(edge > cutoff)
    keep = (x > 3) & (y > 3) & (x < data.shape[1] - 4) & (y < data.shape[0] - 4)
    x, y = x[keep], y[keep]
    if len(x) < 20:
        raise TargetLost("Insufficient visible limb to determine the disk center")
    order = np.argsort(edge[y, x])[-1400:]
    x, y = x[order], y[order]
    strength = edge[y, x]
    points = np.column_stack((x, y))
    normal = np.column_stack((gx[y, x], gy[y, x])) / strength[:, None]
    # The intensity gradient points inward at either an illuminated lunar
    # limb or the photosphere. Candidate centers from a terminator disagree.
    candidates = points + small_radius * normal
    threshold = max(2., min(6., small_radius * .015))
    def residual(center):
        return np.linalg.norm(points - center, axis=1) - small_radius
    seed = max(candidates[::max(1, len(candidates)//72)], key=lambda c: (
        np.sum(np.exp(-.5 * (residual(c)/threshold)**2))))
    fit = optimize.least_squares(residual, seed, loss="soft_l1", f_scale=threshold, max_nfev=18)
    inliers = np.abs(residual(fit.x)) < threshold * 1.7
    arc = points[inliers] - fit.x
    if len(arc) < 20 or np.linalg.norm(np.ptp(arc, axis=0)) < min(small_radius * .22, min(data.shape) * .35):
        raise TargetLost("Limb arc is too short or unstable to center safely")
    refined = optimize.least_squares(lambda c: np.linalg.norm(points[inliers]-c, axis=1)-small_radius,
                                     fit.x, max_nfev=12)
    return tuple(float(value * sample) for value in refined.x)


class PlanetaryTracker:
    def __init__(self):
        self.template = None
        self.anchor = None
        self.last = None

    def lock(self, image, x, y):
        x, y = round(x), round(y)
        if not (15 <= x < image.shape[1]-15 and 15 <= y < image.shape[0]-15):
            raise TargetLost("Select a feature away from the border")
        patch = image[y-15:y+16, x-15:x+16].astype(np.float32)
        patch -= patch.mean()
        if patch.std() < 2:
            raise TargetLost("Select a higher-contrast surface feature")
        self.anchor = self.last = (x, y)
        self.template = patch

    def feature(self, image):
        if self.template is None:
            raise TargetLost("Select a feature in the preview")
        x, y = map(round, self.last)
        left, top = max(0, x-96), max(0, y-96)
        patch = image[top:y+97, left:x+97].astype(np.float32)
        kernel = np.ones(self.template.shape, dtype=np.float32)
        sums = signal.fftconvolve(patch, kernel, mode="valid")
        squares = signal.fftconvolve(patch**2, kernel, mode="valid")
        variance = np.maximum(1, squares - sums**2 / kernel.size)
        score = signal.fftconvolve(patch, self.template[::-1, ::-1], mode="valid")
        score /= np.sqrt(variance * np.sum(self.template**2))
        row, col = np.unravel_index(score.argmax(), score.shape)
        if score[row, col] < .52:
            raise TargetLost("Surface feature lost")
        def sub(values, index):
            if not 0 < index < len(values)-1:
                return 0.
            a, b, c = values[index-1:index+2]
            denom = a - 2*b + c
            return float(np.clip(.5*(a-c)/denom, -.5, .5)) if denom < 0 else 0.
        self.last = (left+col+15+sub(score[row], col), top+row+15+sub(score[:, col], row))
        return self.last

    def measure(self, image, method, radius=None):
        if method == "planet":
            return centroid(image, radius)
        if method == "feature":
            return self.feature(image)
        x, y = limb_center(image, radius or 0)
        if method == "partial" and self.template is not None:
            self.feature(image)  # Correlation vetoes a misleading limb match.
        return x, y
