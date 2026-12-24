"""AstroApp observatory server."""

__version__ = "0.6.1-rc.1"

from astropy.utils import iers

# Offline use relies on bundled Earth-orientation predictions even after
# the 30-day online refresh interval. Configure before any coordinate work.
iers.conf.auto_download = False
iers.conf.auto_max_age = None
