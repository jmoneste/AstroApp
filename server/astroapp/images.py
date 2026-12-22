"""FITS storage and JPEG preview utilities."""
import errno
import io
import os
import tempfile
from pathlib import Path
import numpy as np
from astropy.io import fits
from PIL import Image


def write_fits_atomic(destination: Path, pixels: np.ndarray, metadata: dict, *, mode=0o640):
    destination = Path(destination)
    if pixels.ndim not in (2, 3) or pixels.size == 0:
        raise ValueError("Expected a nonempty two- or three-dimensional image")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".astroapp-", suffix=".tmp", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            hdu = fits.PrimaryHDU(data=pixels)
            for key, value in metadata.items():
                if not isinstance(key, str) or not key or len(key) > 8 or not key.replace("_", "").replace("-", "").isalnum():
                    raise ValueError("Invalid FITS metadata key")
                if key.upper() in {"SIMPLE", "BITPIX", "NAXIS", "BSCALE", "BZERO", "EXTEND"} or key.upper().startswith("NAXIS"):
                    raise ValueError("Cannot override structural FITS metadata")
                hdu.header[key.upper()] = value
            hdu.writeto(out, output_verify="exception")
            out.flush()
            if os.fstat(out.fileno()).st_mode & 0o777 != mode:
                try:
                    os.fchmod(out.fileno(), mode)
                except PermissionError:
                    if (os.fstat(out.fileno()).st_mode & mode) != mode:
                        raise
                if os.fstat(out.fileno()).st_mode & mode != mode:
                    raise PermissionError("The capture filesystem masks the required FITS file permissions")
            os.fsync(out.fileno())
        # Hard-link within the same filesystem gives an atomic, no-overwrite publication.
        try:
            os.link(temp_name, destination)
        except OSError as exc:
            if exc.errno not in (errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS):
                raise
            with destination.open("xb"):
                pass
            try:
                os.replace(temp_name, destination)
            except OSError:
                destination.unlink(missing_ok=True)
                raise
    finally:
        Path(temp_name).unlink(missing_ok=True)


def bayer_at_origin(sensor_x, sensor_y, start_x, start_y, pattern="RGGB"):
    matrix = (pattern[:2],pattern[2:])
    return "".join(matrix[(y + start_y - sensor_y) % 2][(x + start_x - sensor_x) % 2]
                   for y in range(2) for x in range(2))


def debayer(pixels, pattern):
    from scipy.ndimage import convolve

    grid = np.array(list(pattern)).reshape(2, 2)
    y, x = np.ogrid[:pixels.shape[0], :pixels.shape[1]]
    samples = pixels.astype(np.float32)
    channels = []
    kernel = np.array([[1, 2, 1], [2, 4, 2], [1, 2, 1]], dtype=np.float32)
    for channel in "RGB":
        mask = (grid[y % 2, x % 2] == channel).astype(np.float32)
        weight = convolve(mask, kernel, mode="constant")
        values = convolve(samples * mask, kernel, mode="constant")
        channels.append(np.divide(values, weight, out=np.zeros_like(values), where=weight > 0))
    return np.stack(channels, axis=-1)


def preview_white_balance_enabled(camera_number):
    from .database import connection
    with connection() as db:
        row = db.execute("SELECT value FROM app_metadata WHERE key=?",
                         (f"preview_white_balance:{camera_number}",)).fetchone()
    return row is not None and row[0] == "1"


def set_preview_white_balance(camera_number, enabled):
    from .database import connection
    with connection() as db:
        db.execute("INSERT OR REPLACE INTO app_metadata VALUES(?,?)",
                   (f"preview_white_balance:{camera_number}", str(int(enabled))))


def preview_white_balance(rgb, max_adu=None):
    """Estimate channel gains from robust linear signal levels for display only."""
    data = np.asarray(rgb, dtype=np.float32)
    sample = data[::max(1, data.shape[0]//256), ::max(1, data.shape[1]//256)].reshape(-1, 3)
    valid = np.all(np.isfinite(sample), axis=1)
    if max_adu is not None:
        valid &= np.all(sample < .98*max_adu, axis=1)
    sample = sample[valid]
    if len(sample) < 50:
        return data
    floor, median, upper = np.percentile(sample, [5, 50, 95], axis=0)
    signal = np.maximum(upper-floor, median)
    if np.any(signal <= 0):
        return data
    reference = float(np.median(signal))
    gains = np.clip(reference/signal, .25, 4.)
    return data*gains


def jpeg_preview(pixels: np.ndarray, max_width=1920, max_height=1080, quality=85, bayer=None, max_adu=None,
                 white_balance=False, flat=False):
    if max_width <= 0 or max_height <= 0 or not 1 <= quality <= 95:
        raise ValueError("Invalid JPEG settings")
    if max_adu is None and np.issubdtype(pixels.dtype, np.unsignedinteger):
        max_adu = np.iinfo(pixels.dtype).max
    if flat and bayer and pixels.ndim == 2 and min(pixels.shape) >= 4:
        # Normalize the four CFA planes independently for inspection of dust,
        # vignetting and gradients, without modifying the saved scientific data.
        height, width = (n//2*2 for n in pixels.shape)
        planes = [pixels[y:height:2, x:width:2].astype(np.float32) for y in range(2) for x in range(2)]
        pixels = np.mean([plane/max(1,float(np.median(plane))) for plane in planes], axis=0)
        bayer, max_adu = None, None
    if bayer and pixels.ndim == 2 and min(pixels.shape) >= 4:
        # Retain the CFA phase while bounding the memory needed by interpolation.
        ratio = max(pixels.shape[1]/max_width, pixels.shape[0]/max_height)
        stride = max(1, int(ratio // 2) * 2 + 1)
        pixels = debayer(pixels[::stride, ::stride], bayer)
    if pixels.ndim == 2:
        data = pixels.astype(np.float64)
    elif pixels.ndim == 3 and pixels.shape[-1] == 3:
        data = (preview_white_balance(pixels, max_adu) if white_balance else pixels).astype(np.float64)
    else:
        raise ValueError("Expected monochrome or RGB image")
    finite = data[np.isfinite(data)]
    if not finite.size:
        raise ValueError("Image has no finite pixels")
    low, high = np.percentile(finite, [0.5, 99.5])
    # A narrow percentile range in a covered exposure represents read noise,
    # so bound the gain of the display stretch using the camera's ADU range.
    minimum_span = max(.02, .02*abs(float(np.median(finite)))) if flat else max(1, .04 * max_adu) if max_adu is not None and np.isfinite(max_adu) else 1
    high = max(high, low + minimum_span)
    out = np.clip((np.nan_to_num(data, nan=low) - low) / (high - low), 0, 1)
    out = (255*out if flat else np.arcsinh(10*out) * (255/np.arcsinh(10))).astype(np.uint8)
    image = Image.fromarray(out)
    image.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO(); image.save(buffer, format="JPEG", quality=quality)
    return buffer.getvalue()


def adu_histogram(pixels):
    """Count linear pixel values and provide a closer view of the main signal."""
    values = np.asarray(pixels).reshape(-1)
    if not np.issubdtype(values.dtype, np.integer):
        values = values[np.isfinite(values)]
    if not values.size:
        raise ValueError("Image has no finite pixel values")

    minimum, maximum = float(values.min()), float(values.max())
    integer = np.issubdtype(values.dtype, np.integer)

    def bins(low, high):
        if integer:
            low, high = np.floor(low) - .5, np.ceil(high) + .5
            count = min(256, int(high - low))
        else:
            if low == high:
                low, high = low - .5, high + .5
            count = 256
        counts, edges = np.histogram(values, bins=count, range=(low, high))
        return {"edges": edges.tolist(), "counts": counts.tolist()}

    sample = values[::max(1, (values.size + 199_999) // 200_000)]
    low, high = np.percentile(sample, [0.5, 99.5])
    margin = max(1 if integer else 0, (high - low) * .08)
    return {
        "pixels": int(values.size), "minimum": minimum, "maximum": maximum,
        "full": bins(minimum, maximum),
        "detail": bins(max(minimum, float(low) - margin), min(maximum, float(high) + margin)),
    }
