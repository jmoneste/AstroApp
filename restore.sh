#!/usr/bin/env bash
set -euo pipefail
umask 077
if (( EUID != 0 )) || (( $# != 2 )) || [[ "$2" != --replace-database ]]; then
    echo "Usage: sudo ./restore.sh /path/backup.tar.gz --replace-database" >&2; exit 1
fi
. /etc/astroapp/astroapp.env
working=$(mktemp -d)
trap 'rm -rf "$working"' EXIT
tar -xOzf "$1" database.sqlite3 > "$working/database.sqlite3"
[[ $(sqlite3 "$working/database.sqlite3" 'PRAGMA integrity_check;') == ok ]]
sqlite3 "$working/database.sqlite3" 'SELECT version FROM schema_migrations;' >/dev/null
systemctl stop astroapp
sqlite3 "$ASTROAPP_DB" ".backup '$working/previous.sqlite3'"
previous=$(mktemp "${ASTROAPP_DB}.pre-restore.XXXXXXXX")
install -m 0600 "$working/previous.sqlite3" "$previous"
sqlite3 "$ASTROAPP_DB" ".restore '$working/database.sqlite3'"
sqlite3 "$ASTROAPP_DB" 'DELETE FROM sessions;'
chown astroapp:astroapp "$ASTROAPP_DB"
systemctl start astroapp
echo "Database restored. Previous database saved at $previous."
