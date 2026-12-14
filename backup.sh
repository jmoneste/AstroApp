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
tar -C "$working" -czf "$working/backup.tar.gz" database.sqlite3
install -m 0600 "$working/backup.tar.gz" "$destination"
echo "Database backup saved at $destination. Back up configuration and image roots separately."
