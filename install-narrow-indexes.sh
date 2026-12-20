#!/usr/bin/env bash
# Install all-sky Gaia DR2/Tycho-2 LIGHT indexes from Astrometry.net's mirror.
set -euo pipefail
directory=${ASTROAPP_INDEX_DIR:-/usr/share/astrometry}
base=https://portal.nersc.gov/project/cosmo/temp/dstn/index-5200/LITE
install -d -m 0755 "$directory"
scales=(04 03 05 06 02)
if (( $# )); then scales=("$@"); fi
for scale in "${scales[@]}"; do
    [[ $scale =~ ^0[2-6]$ ]] || { echo "Select index scales 02 to 06" >&2; exit 2; }
done
download='
set -e
name=$1
file="$directory/$name"
[[ -s "$file" ]] && exit 0
partial=$(mktemp "$file.part.XXXXXX")
trap '\''rm -f "$partial"'\'' EXIT
curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 --max-time 900 "$base/$name" -o "$partial"
[[ $(head -c 8 "$partial") == "SIMPLE  " ]]
size=$(stat -c %s "$partial")
(( size > 2880 && size % 2880 == 0 ))
chmod 0644 "$partial"
mv -f "$partial" "$file"
'
export directory base
for scale in "${scales[@]}"; do
    printf 'Installing all-sky index 52%s\n' "$scale"
    printf "index-52%s-%02d.fits\n" $(printf "$scale %s\n" {0..47}) |
        xargs -r -P 8 -n 1 bash -c "$download" _
done
