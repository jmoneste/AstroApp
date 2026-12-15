#!/usr/bin/env bash
set -euo pipefail

output=${1:?Pass a destination for the compiled driver}
packaging=$(dirname "$(realpath "$0")")
revision=10a92d42f88e4264d164b112241dfa5cbece2ba3
source_url="https://raw.githubusercontent.com/indilib/indi/$revision/drivers/power"
sources=$(mktemp -d)
trap 'rm -rf "$sources"' EXIT
while read -r checksum file; do
    curl -fsSL --retry 2 --max-time 30 "$source_url/$file" -o "$sources/$file"
    printf '%s  %s\n' "$checksum" "$sources/$file" | sha256sum --check --status
done <<'SOURCES'
2e70aecba6d0b9d952c3a08faca8b9a72d52a158ca331325cceb8940f20aa523 Terrans_PowerBoxGo_V2.cpp
b80fb2639d1f43b35d69c75f0ff4992fbee090be5fb0d93419c7fd87f50f6bbb Terrans_PowerBoxGo_V2.h
SOURCES
patch --batch --forward -d "$sources" -p1 < "$packaging/terrans-powerbox-readback.patch"
touch "$sources/config.h"
g++ -std=c++17 -O2 -pthread -I/usr/include/libindi -I"$sources" \
    "$sources/Terrans_PowerBoxGo_V2.cpp" -lindidriver -o "$sources/indi_terrans_powerboxgo_v2"
install -D -m 0755 "$sources/indi_terrans_powerboxgo_v2" "$output"
