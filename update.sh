#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
if (( EUID != 0 )); then echo "Run sudo ./update.sh" >&2; exit 1; fi
if [[ -e /etc/astroapp/astroapp.env ]]; then
    install -d -m 0700 /var/backups/astroapp
    bash ./backup.sh "/var/backups/astroapp/pre-update-$(date -u +%Y%m%dT%H%M%SZ).tar.gz"
fi
exec bash ./install.sh
