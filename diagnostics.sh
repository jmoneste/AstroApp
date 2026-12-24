#!/usr/bin/env bash
set -eu
. /etc/os-release
printf '%s\n' "$PRETTY_NAME" "$(uname -m)"
for tool in python3 node nginx solve-field indiserver phd2; do
    command -v "$tool" || true
done
for service in astroapp nginx astroapp-indi astroapp-network astroapp-alerts NetworkManager; do
    printf '%s ' "$service"
    systemctl is-active "$service" || true
done
curl -fsS http://127.0.0.1:8000/api/status || true
printf '\n'
df -h --output=size,used,avail,pcent /var/lib/astroapp /srv/astroapp 2>/dev/null || true
find /usr/share/astrometry -maxdepth 1 -name 'index-*.fits' -printf '%f\n' 2>/dev/null || true
