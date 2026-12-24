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


def planet_near(image, prediction, radius=None, tolerance=10):
    """Identify a source near the solved ephemeris position, never elsewhere."""
    x, y = map(float, prediction)
    if not (0 <= x < image.shape[1] and 0 <= y < image.shape[0]):
        raise TargetLost("The solved planet position lies outside the camera field")
    search = max(14, tolerance*3, (radius or 0)*3+8)
    left, top = max(0,int(x-search)), max(0,int(y-search))
    right, bottom = min(image.shape[1],int(x+search+1)), min(image.shape[0],int(y+search+1))
    patch=image[top:bottom,left:right].astype(np.float32)
    sigma=max(.8,min(4.,(radius or 0)/6))
    clean=ndimage.gaussian_filter(patch,sigma)
    background=float(np.median(clean))
    noise=1.4826*float(np.median(np.abs(clean-background)))
    labels,count=ndimage.label(clean>background+max(4,5*noise))
    sizes=np.bincount(labels.ravel(),minlength=count+1)
    minimum_area=max(5,math.pi*(radius or 0)**2*.18)
    detected=[]
    for label in np.flatnonzero(sizes>=minimum_area):
        if label==0:
            continue
        yy,xx=ndimage.center_of_mass(np.maximum(clean-background,0),labels,int(label))
        candidate=np.array([xx+left,yy+top])
        distance=float(np.linalg.norm(candidate-[x,y]))
        if distance<=max(tolerance*2,(radius or 0)*.75+5):
            detected.append((distance,candidate))
    if not detected:
        raise TargetLost("No planetary source agrees with the solved ephemeris")
    return min(detected,key=lambda item:item[0])[1]



def limb_center(image, radius, return_radius=False):
    """Fit the illuminated outer limb using edge position and inward normals."""
    if not math.isfinite(radius) or radius < 5:
        raise TargetLost("Enter valid optics to calculate the apparent limb radius")
    sample = max(1, int(max(image.shape) / 850))
    data = image[::sample, ::sample].astype(np.float32)
    nominal = radius / sample
    smooth = ndimage.gaussian_filter(data, 1.5)
    gy, gx = np.gradient(smooth)
    edge = np.hypot(gx, gy)
    dark, bright = np.percentile(smooth, (5, 99.5))
    if bright-dark < 5:
        raise TargetLost("No contrasted solar or lunar limb is visible")
    cutoff = max(1., float(np.percentile(edge, 96)), float(bright-dark)*.035)
    ridge = (edge >= ndimage.maximum_filter(edge, size=3)*.65) & (edge > cutoff)
    y, x = np.nonzero(ridge)
    keep = (x > 3) & (y > 3) & (x < data.shape[1]-4) & (y < data.shape[0]-4)
    x, y = x[keep], y[keep]
    if len(x) < 20:
        raise TargetLost("Insufficient visible limb to determine the disk center")
    order = np.argsort(edge[y,x])[-2200:]
    x, y = x[order], y[order]
    strength = edge[y,x]
    points = np.column_stack((x,y))
    normal = np.column_stack((gx[y,x],gy[y,x]))/strength[:,None]
    threshold = max(2.2,min(6.,nominal*.018))

    def support(center, r):
        vectors = center-points
        lengths = np.maximum(np.linalg.norm(vectors,axis=1),1e-6)
        alignment = np.sum(vectors*normal,axis=1)/lengths
        return (np.abs(lengths-r) < 2*threshold) & (alignment > .7)

    def score(center, r):
        good = support(center,r)
        if good.sum() < 12:
            return 0.
        # Favor a broad coherent arc over a strong local spot or crater.
        spread = np.linalg.norm(np.ptp(points[good],axis=0))
        return float(good.sum())*min(1.,spread/max(15.,min(nominal*.45,min(data.shape)*.5)))

    seeds = range(0,len(points),max(1,len(points)//120))
    # The effective focal length is often approximate (Barlow spacing,
    # reducers), so seed a wider radius range than the ephemeris alone.
    center, fitted_radius = max(
        ((points[i]+r*normal[i],r) for i in seeds for r in (nominal*.75,nominal*.9,nominal,nominal*1.1,nominal*1.3)),
        key=lambda pair:score(*pair))
    good = support(center,fitted_radius)
    if good.sum() < 20:
        raise TargetLost("No coherent illuminated outer limb was detected")
    arc = points[good]-center
    angles = np.sort(np.arctan2(arc[:,1],arc[:,0]))
    coverage = 2*np.pi-np.max(np.diff(np.r_[angles,angles[0]+2*np.pi]))
    # A short, partially visible arc has an ill-conditioned free-radius fit.
    # Use the ephemeris radius there; a broad limb can refine the actual scale.
    if coverage >= np.deg2rad(100):
        fit = optimize.least_squares(lambda params: np.linalg.norm(points[good]-params[:2],axis=1)-params[2],
                                     [*center,fitted_radius],bounds=([-np.inf,-np.inf,.65*nominal],[np.inf,np.inf,1.45*nominal]),
                                     loss="soft_l1",f_scale=threshold,max_nfev=35)
        center, fitted_radius = fit.x[:2],fit.x[2]
    else:
        fitted_radius=fitted_radius if abs(fitted_radius-nominal)>.2*nominal else nominal
        fit=optimize.least_squares(lambda c:np.linalg.norm(points[good]-c,axis=1)-fitted_radius,
                                   center,loss="soft_l1",f_scale=threshold,max_nfev=35)
        center=fit.x
    good=support(center,fitted_radius)
    if good.sum()<20 or np.linalg.norm(np.ptp(points[good],axis=0)) < min(nominal*.24,min(data.shape)*.35):
        raise TargetLost("Limb arc is too short or unstable to center reliably")
    # A real limb separates a bright disk from dark sky all along the arc.
    # Noise, clouds and surface texture produce edges without that step.
    arc_points = points[good].astype(np.float64)
    outward = arc_points-center
    outward /= np.maximum(np.linalg.norm(outward,axis=1),1e-6)[:,None]
    reach = max(3., min(12., fitted_radius*.05))
    def sample_at(locations):
        return ndimage.map_coordinates(smooth,[locations[:,1],locations[:,0]],order=1,mode="nearest")
    inside = sample_at(arc_points-outward*reach)
    outside = sample_at(arc_points+outward*reach)
    noise = 1.4826*float(np.median(np.abs(data-ndimage.median_filter(data,3))))+1e-6
    step = inside-outside
    typical = float(np.median(step))
    if (typical < max(6*noise, .25*(bright-dark), .35*float(np.median(inside)))
            or float(np.mean(step > .5*typical)) < .7):
        raise TargetLost("Edges were found but no bright disk limb against dark sky")
    result = tuple(float(value*sample) for value in center)
    return (result, float(fitted_radius*sample)) if return_radius else result


def limb_distance(image, radius):
    """Signed pixel distance from the frame center out to the visible limb.

    Negative when the frame center lies inside the disk. Along the limb
    normal this is precise even for a nearly straight arc whose center along
    the limb direction is undetermined."""
    (x, y), fitted = limb_center(image, radius, return_radius=True)
    middle = np.array([(image.shape[1]-1)/2, (image.shape[0]-1)/2])
    return float(np.linalg.norm(middle-np.array([x, y]))-fitted)


def full_scale(frame, bits=None):
    """Saturation level of a frame, allowing for left-justified 16-bit data."""
    if frame.dtype == np.uint8:
        return 255.
    if bits and 8 <= bits < 16 and float(frame.max()) <= 2**bits-1:
        return float(2**bits-1)
    return 65535. if np.issubdtype(frame.dtype, np.integer) else max(1., float(np.max(frame)))


def disk_presence(image, radius, scale_max, sky_level=None):
    """Classify a frame while searching for the Moon or Sun.

    Returns (kind, value): ("limb", (x, y)) with the fitted disk center,
    ("inside", level) when the sensor sits inside a bright disk, ("partial",
    (x, y)) with the centroid of a bright region whose limb is too short to
    fit, or ("sky", level) for an empty field."""
    try:
        return "limb", limb_center(image, radius)
    except TargetLost:
        pass
    sample = max(1, int(max(image.shape) / 600))
    data = ndimage.gaussian_filter(image[::sample, ::sample].astype(np.float32), 1.5)
    level = float(np.median(data))
    dark = float(np.percentile(data, 2))
    bright = float(np.percentile(data, 99.5))
    # Inside the disk even the darkest parts of the field are well lit.
    floor = max(.05*scale_max, 2.5*sky_level if sky_level else 0)
    if dark >= floor:
        return "inside", level
    lit = data > max((dark+bright)/2, floor)
    fraction = float(lit.mean())
    if bright >= floor and .03 <= fraction:
        y, x = ndimage.center_of_mass(lit)
        return "partial", (float(x*sample), float(y*sample))
    return "sky", level


def contrast_point(image, size=31):
    """Highest-contrast feature near the frame center, for surface locking."""
    half = size//2
    height, width = image.shape
    best, where = -1., None
    step = max(8, size//2)
    for y in range(max(half+8, height//4), min(height-half-8, 3*height//4)+1, step):
        for x in range(max(half+8, width//4), min(width-half-8, 3*width//4)+1, step):
            patch = image[y-half:y+half+1, x-half:x+half+1]
            value = float(patch.std())
            if value > best:
                best, where = value, (x, y)
    if where is None:
        raise TargetLost("The frame is too small to select a surface feature")
    return where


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


def prominence_view(frame, x, y, radius, *, gamma=.45, disk_level=0.):
    """Stretch emission outside the fitted limb with a separate disk level."""
    gray = luminance(frame).astype(np.float32)
    yy, xx = np.ogrid[:gray.shape[0], :gray.shape[1]]
    outside = (xx-x)**2+(yy-y)**2 >= radius**2
    sky = gray[outside]
    if sky.size < 16:
        raise TargetLost("No off-limb area is visible")
    black, white = np.percentile(sky, (30,99.8))
    stretched = np.clip((gray-black)/max(white-black,1),0,1)**gamma
    return np.rint(np.where(outside,stretched,stretched*disk_level)*255).astype(np.uint8)


def detail_score(frame, method="edges"):
    """Exposure-normalized fine detail from linear video, with noise suppression."""
    raw = luminance(frame).astype(np.float32)
    low,high = np.percentile(raw,(5,99.5))
    if high-low < 8:
        return 0.
    # Normalize brightness without normalizing away contrast lost to blur.
    normalized=np.clip((raw-low)/max(abs(high),1.),0,1)
    smooth=ndimage.gaussian_filter(normalized,1.)
    if method=="fourier":
        # Difference of Gaussians measures a band of spatial frequencies
        # while suppressing both large gradients and high-frequency noise.
        detail=smooth-ndimage.gaussian_filter(normalized,2.5)
    else:
        dy,dx=np.gradient(smooth)
        detail=np.hypot(dx,dy)
    return float(np.mean(detail**2))
