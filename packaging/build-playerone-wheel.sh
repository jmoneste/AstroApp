#!/usr/bin/env bash
set -euo pipefail

# INDI 2.2.x packages on Ubuntu can predate the upstream Phoenix hotplug fix.
# Build only the wheel driver and link against the installed INDI and vendor SDK.
output=${1:?Pass a destination for the compiled driver}
revision=e52f0be217673bb2ea6eb99548cbbc18d168fa7d
source_url="https://raw.githubusercontent.com/indilib/indi-3rdparty/$revision"
sources=$(mktemp -d)
trap 'rm -rf "$sources"' EXIT
while read -r checksum directory file; do
    curl -fsSL --retry 2 --max-time 30 "$source_url/$directory/$file" -o "$sources/$file"
    printf '%s  %s\n' "$checksum" "$sources/$file" | sha256sum --check --status
done <<'SOURCES'
1327a54430a1153087a758e9078450c2f5a29d58d3f373331a2a1ead84de0dc0 indi-playerone playerone_wheel.cpp
55f23695bf09108707e476622aeaa40f4e7e334a617d206499c3457753f9817f indi-playerone playerone_wheel.h
f224dcb80dba1c3433cfa3729e92d0854a08471ac3f9fe8ee6c1d238d8710c90 indi-playerone playerone_wheel_hotplug_handler.cpp
af27bc57360011c65da6368a66ec4d1d5b67d1a6a9dfbb275e8bccb7d37e36cd indi-playerone playerone_wheel_hotplug_handler.h
b37926e5062400189b921dc7e7ce528abdcb4b3c4abacf5bb44700de33e6a538 libplayerone PlayerOnePW.h
SOURCES
printf '#define PLAYERONE_VERSION_MAJOR 1\n#define PLAYERONE_VERSION_MINOR 26\n' > "$sources/config.h"
g++ -std=c++17 -O2 -pthread -I/usr/include/libindi -I"$sources" \
    "$sources/playerone_wheel.cpp" "$sources/playerone_wheel_hotplug_handler.cpp" \
    -lindidriver -l:libPlayerOnePW.so.1 -o "$sources/indi_playerone_wheel"
install -D -m 0755 "$sources/indi_playerone_wheel" "$output"
