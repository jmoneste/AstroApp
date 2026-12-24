#!/usr/bin/env bash
set -euo pipefail
umask 077
if (( EUID != 0 )) || (( $# != 1 )); then echo "Usage: sudo ./backup.sh /path/backup.tar.gz" >&2; exit 1; fi
. /etc/astroapp/astroapp.env
destination=$(realpath -m "$1")
if [[ -e "$destination" ]]; then echo "Backup destination already exists" >&2; exit 1; fi
working=$(mktemp -d)
trap 'rm -rf "$working"' EXIT
sqlite3 "$ASTROAPP_DB" ".backup '$working/database.sqlite3'"
cp -a /etc/astroapp "$working/settings"
if [[ -f /var/lib/astroapp-network/hotspot.json ]]; then
    install -m 0600 /var/lib/astroapp-network/hotspot.json "$working/settings/hotspot.json"
fi
tar -C "$working" -czf "$working/backup.tar.gz" database.sqlite3 settings
install -m 0600 "$working/backup.tar.gz" "$destination"
echo "Database and settings saved at $destination. It contains private keys, so keep it safe. Back up images separately."
