#!/usr/bin/env bash
set -euo pipefail
if (( EUID != 0 )) || (( $# != 4 )); then
    echo 'Usage: sudo bash configure-phd2.sh "INDI guide camera name" "INDI mount name" guide_focal_mm guide_pixel_um' >&2
    exit 2
fi
work=$(mktemp -d)
trap 'rm -rf "$work"; systemctl start astroapp-phd2' EXIT
chown astroapp:astroapp "$work"
systemctl stop astroapp-phd2
phd() { (cd "$work"; runuser -u astroapp -- env HOME=/var/lib/astroapp timeout 20s xvfb-run -a /usr/bin/phd2 "$@"); }
phd "--save=$work/original"
python3 - "$work" "$@" <<'PY'
import math
import re
import sys
from pathlib import Path

work, camera, mount, focal, pixel = sys.argv[1:]
focal, pixel = int(focal), float(pixel)
if not 0 < focal <= 20000 or not math.isfinite(pixel) or not 0 < pixel <= 100:
    raise SystemExit("Enter a positive guide focal length in mm and pixel size in µm.")
if any(not name.strip() or any(ch in name for ch in '\t\n\r\\') for name in (camera, mount)):
    raise SystemExit("Enter valid INDI device names.")
work = Path(work)
header, *lines = (work / "original").read_text().splitlines()
if not header.startswith("PHD Config "):
    raise SystemExit("Unrecognized PHD2 configuration export.")
entries = {line.split("\t", 1)[0].lstrip("/"): line for line in lines if line}
numbers = [int(match[1]) for key in entries if (match := re.match(r"profile/(\d+)/", key))]
prefix = f"profile/{max(numbers, default=0) + 1}"
profile = {
    "name": (1, f"AstroApp {camera} / {mount} ({prefix.split('/')[-1]})"),
    "camera/LastMenuChoice": (1, f"INDI Camera [{camera}]"),
    "camera/pixelsize": (4, pixel),
    "scope/LastMenuChoice": (1, f"INDI Mount [{mount}]"),
    "indi/INDIhost": (1, "127.0.0.1"),
    "indi/INDIport": (3, 7624),
    "indi/INDIcam": (1, camera),
    "indi/INDImount": (1, mount),
    "frame/focalLength": (3, focal),
}
for key, (kind, value) in {
    "ServerMode": (2, 1), "currentProfile": (3, prefix.split("/")[-1]),
    **{f"{prefix}/{key}": data for key, data in profile.items()},
}.items():
    entries[key] = f"/{key}\t{kind}\t{value}"
(work / "updated").write_text("\n".join([header, *entries.values()]) + "\n")
PY
if ! phd "--load=$work/updated"; then
    phd "--load=$work/original"
    exit 1
fi
echo 'PHD2 profile created. Open Imaging → Guiding to connect and calibrate.'
