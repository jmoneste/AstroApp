#!/usr/bin/env bash
set -Eeuo pipefail
umask 022
cd "$(dirname "$(realpath "$0")")"

if (( EUID != 0 )); then
    echo "Run sudo ./install.sh" >&2
    exit 1
fi
. /etc/os-release
if [[ "${ID:-}" != ubuntu ]]; then
    echo "AstroApp requires Ubuntu. Detected: ${PRETTY_NAME:-unknown}." >&2
    exit 1
fi
case "$(dpkg --print-architecture)" in amd64|arm64) ;; *) echo "Unsupported CPU architecture." >&2; exit 1;; esac
packages=()
if [[ ! -d /run/systemd/system ]]; then
    echo "A booted Ubuntu system with systemd is required." >&2
    exit 1
fi
if [[ ! -t 0 && ! -f /var/lib/astroapp/database/astroapp.sqlite3 && ! -f /etc/astroapp/astroapp.env ]]; then
    echo "An interactive terminal is required to configure the first administrator." >&2
    exit 1
fi
exec 9>/run/lock/astroapp-install.lock
flock -n 9
export DEBIAN_FRONTEND=noninteractive
apt-get update
if [[ ! -s frontend/dist/index.html || ! -d frontend/dist/assets ]]; then
    packages+=(nodejs npm)
fi
echo "Installing AstroApp on ${PRETTY_NAME:-Ubuntu} ($(dpkg --print-architecture))."
apt-get install -y ca-certificates openssl acl sudo python3 python3-venv pkg-config nginx curl sqlite3 iproute2 usbutils ntfs-3g rsync astrometry.net \
    astrometry-data-tycho2-07 astrometry-data-tycho2-08 astrometry-data-tycho2-09 astrometry-data-tycho2-10-19 "${packages[@]}"

if [[ "${ASTROAPP_INSTALL_NARROW_INDEXES:-0}" == 1 ]]; then
    bash ./install-narrow-indexes.sh
fi

if [[ "${ASTROAPP_INSTALL_GPS:-0}" == 1 ]]; then
    apt-get install -y gpsd gpsd-clients
fi

getent passwd astroapp >/dev/null || useradd --system --home-dir /var/lib/astroapp --shell /usr/sbin/nologin astroapp
install -d -m 0755 /opt/astroapp/releases /etc/astroapp
if [[ ! -e /etc/astroapp/astroapp.env ]]; then
    install -m 0640 -o root -g astroapp packaging/astroapp.env /etc/astroapp/astroapp.env
fi
set -a
. /etc/astroapp/astroapp.env
set +a
install -d -m 0750 -o astroapp -g astroapp "$ASTROAPP_DATA" "$(dirname "$ASTROAPP_DB")" "$ASTROAPP_PREVIEWS"
# Use the official fixed JPL DE440s kernel for precise offline planetary pointing.
ephemeris_file=${ASTROAPP_EPHEMERIS_FILE:-"$ASTROAPP_DATA/ephemeris/de440s.bsp"}
ephemeris_sha=c1c7feeab882263fc493a9d5a5b2ddd71b54826cdf65d8d17a76126b260a49f2
if ! printf '%s  %s\n' "$ephemeris_sha" "$ephemeris_file" | sha256sum -c --status 2>/dev/null; then
    install -d -m 0755 "$(dirname "$ephemeris_file")"
    ephemeris_part=$(mktemp "$ephemeris_file.part.XXXXXX")
    if ! curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 --max-time 300 \
        https://ssd.jpl.nasa.gov/ftp/eph/planets/bsp/de440s.bsp -o "$ephemeris_part" ||
       ! printf '%s  %s\n' "$ephemeris_sha" "$ephemeris_part" | sha256sum -c --status; then
        rm -f "$ephemeris_part"
        echo "Could not install the verified JPL planetary ephemeris." >&2
        exit 1
    fi
    chmod 0644 "$ephemeris_part"
    mv -f "$ephemeris_part" "$ephemeris_file"
fi

getent group astroimages >/dev/null || groupadd --system astroimages
usermod -aG astroimages astroapp
if [[ -n "${SUDO_USER:-}" && "$SUDO_USER" != root ]]; then
    usermod -aG astroimages "$SUDO_USER"
fi
install -d -m 2770 -o astroapp -g astroimages "$ASTROAPP_IMAGES"
if [[ "$ASTROAPP_IMAGES" == /srv/astroapp/images ]]; then
    find "$ASTROAPP_IMAGES" -xdev -user astroapp -type d -exec chgrp astroimages {} + -exec chmod g+rx,g+s {} +
    find "$ASTROAPP_IMAGES" -xdev -user astroapp -type f -name '*.fits' -exec chgrp astroimages {} + -exec chmod g+r {} +
fi

if [[ "${ASTROAPP_INSTALL_LOCAL_DRIVERS:-1}" == 1 ]]; then
    bash ./install-drivers.sh --prepare
fi

release_root=/opt/astroapp/releases
stage=$(mktemp -d "$release_root/release.XXXXXXXX")
cleanup_releases() {
    local active candidate kept=0
    active=$(readlink -f /opt/astroapp/current || true)
    # Never remove the active release. Keep the newest other successful release.
    while IFS= read -r candidate; do
        [[ "$candidate" == "$active" ]] && continue
        if [[ "$candidate" != "$stage" && -f "$candidate/.release-ok" && "$kept" == 0 ]]; then
            kept=1
            continue
        fi
        rm -rf -- "$candidate"
    done < <(find "$release_root" -mindepth 1 -maxdepth 1 -type d -name 'release.*' -printf '%T@ %p\n' | sort -nr | cut -d' ' -f2-)
}
on_install_exit() {
    local result=$?
    trap - EXIT
    # Failed staging must never delete the live symlink target.
    if [[ $(readlink -f /opt/astroapp/current || true) != "$stage" ]]; then
        cleanup_releases
    fi
    exit "$result"
}
trap on_install_exit EXIT
chmod 0755 "$stage"
install -d "$stage/frontend"
rsync -a --exclude __pycache__ server migrations packaging catalogs "$stage/"
rsync -a --exclude node_modules --exclude dist --exclude '*.tsbuildinfo' frontend/ "$stage/frontend/"
install -m 0755 install.sh install-drivers.sh install-narrow-indexes.sh configure-storage.sh update.sh uninstall.sh backup.sh restore.sh diagnostics.sh "$stage/"
. "$stage/packaging/python-env.sh"
create_astroapp_venv "$stage"
"$stage/venv/bin/python" -m pip install --only-binary=:all: --requirement "$stage/server/requirements.lock"
if [[ -s frontend/dist/index.html && -d frontend/dist/assets ]]; then
    rsync -a frontend/dist/ "$stage/frontend/dist/"
else
    if ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 18 ? 1 : 0)'; then
        echo "Building from source needs Node.js 18 or newer. Use the archive with the built frontend on this Ubuntu release." >&2
        exit 1
    fi
    npm --prefix "$stage/frontend" ci --ignore-scripts
    npm --prefix "$stage/frontend" run build
fi
export PYTHONPATH="$stage/server"
runuser -u astroapp -- "$stage/venv/bin/python" -c 'from astroapp.database import migrate; migrate()'
if [[ $(sqlite3 "$ASTROAPP_DB" 'SELECT COUNT(*) FROM administrators;') == 0 ]]; then
    runuser -u astroapp -- "$stage/venv/bin/python" -m astroapp.cli
fi
install -d -m 0755 /usr/local/libexec
install -o root -g root -m 0755 packaging/astroapp-storage-prepare /usr/local/libexec/astroapp-storage-prepare
install -o root -g root -m 0755 packaging/astroapp-usb-eject /usr/local/libexec/astroapp-usb-eject
visudo -cf packaging/astroapp-usb-eject.sudoers
install -o root -g root -m 0440 packaging/astroapp-usb-eject.sudoers /etc/sudoers.d/astroapp-usb-eject
install -m 0755 packaging/astroapp-usb-mount /usr/local/libexec/astroapp-usb-mount
install -m 0644 packaging/astroapp-usb@.service /etc/systemd/system/astroapp-usb@.service
install -m 0644 packaging/99-astroapp-usb.rules /etc/udev/rules.d/99-astroapp-usb.rules
udevadm control --reload-rules
storage_policy=$(mktemp)
printf '%s\n' 'astroapp ALL=(root) NOPASSWD: /usr/local/libexec/astroapp-storage-prepare ""' > "$storage_policy"
visudo -cf "$storage_policy"
install -o root -g root -m 0440 "$storage_policy" /etc/sudoers.d/astroapp-storage
rm -f "$storage_policy"
visudo -cf packaging/astroapp-poweroff.sudoers
install -o root -g root -m 0440 packaging/astroapp-poweroff.sudoers /etc/sudoers.d/astroapp-poweroff
install -m 0644 packaging/astroapp.service /etc/systemd/system/astroapp.service
if [[ ! -e /etc/nginx/sites-available/astroapp ]]; then
    install -m 0644 packaging/astroapp.nginx /etc/nginx/sites-available/astroapp
fi
if [[ -L /etc/nginx/sites-enabled/default && $(readlink -f /etc/nginx/sites-enabled/default) == /etc/nginx/sites-available/default ]]; then
    unlink /etc/nginx/sites-enabled/default
fi
ln -sfn /etc/nginx/sites-available/astroapp /etc/nginx/sites-enabled/astroapp
if [[ "${ASTROAPP_INSTALL_HTTPS:-1}" == 1 ]]; then
    . packaging/astroapp-tls.sh
    configure_astroapp_tls
fi
# Upgrade existing HTTP and HTTPS sites in place while retaining local settings.
python3 - <<'PYNGINX'
from pathlib import Path
template = Path("packaging/astroapp.nginx").read_text()
marker = "    location = /api/astronomy/solve-upload"
anchor = "    location / {"
block = template[template.index(marker):template.index(anchor)]
for path in Path("/etc/nginx/sites-available").glob("astroapp*"):
    if path.name not in {"astroapp", "astroapp-https"} or not path.is_file():
        continue
    text = path.read_text()
    if marker not in text and anchor in text:
        path.write_text(text.replace(anchor, block + anchor, 1))
PYNGINX
nginx -t
previous=$(readlink /opt/astroapp/current || true)
if [[ -n "$previous" && -d "$previous" && "$previous" == "$release_root"/release.* ]]; then
    touch "$previous/.release-ok"
fi
ln -sfn "$stage" /opt/astroapp/.next
mv -Tf /opt/astroapp/.next /opt/astroapp/current
systemctl daemon-reload
systemctl enable astroapp nginx
legacy_guiding_active=0
if [[ -f /etc/systemd/system/astroapp-phd2.service ]] && systemctl is-active --quiet astroapp-phd2; then
    legacy_guiding_active=1
    systemctl stop astroapp-phd2
fi
if ! systemctl restart astroapp || ! curl --retry 60 --retry-max-time 60 --connect-timeout 2 --max-time 3 --retry-all-errors --retry-delay 1 -fsS http://127.0.0.1:8000/api/status; then
    if [[ -n "$previous" ]]; then
        ln -sfn "$previous" /opt/astroapp/.next
        mv -Tf /opt/astroapp/.next /opt/astroapp/current
        systemctl restart astroapp
    else
        systemctl stop astroapp || true
        unlink /opt/astroapp/current
    fi
    if (( legacy_guiding_active )); then systemctl start astroapp-phd2; fi
    echo "AstroApp health check failed. Inspect journalctl -u astroapp." >&2
    exit 1
fi
touch "$stage/.release-ok"
cleanup_releases
if [[ -f /etc/systemd/system/astroapp-phd2.service ]]; then
    systemctl disable astroapp-phd2
fi
systemctl restart nginx
if [[ "${ASTROAPP_INSTALL_HTTPS:-1}" == 1 ]]; then
    curl --cacert /etc/astroapp/tls/local-ca.crt --retry 3 --retry-all-errors -fsS https://127.0.0.1/api/status
fi
if [[ "${ASTROAPP_INSTALL_LOCAL_DRIVERS:-1}" == 1 ]]; then
    bash ./install-drivers.sh
fi
addresses=$(ip -4 -o addr show scope global | awk '{sub(/\/.*/, "", $4); print $4}' | sort -u)
echo
if [[ -z "$addresses" ]]; then
    echo "No global IPv4 address yet. Check network configuration."
else
    while IFS= read -r address; do
        echo "Open http://$address/ and sign in with the administrator password."
        if [[ -L /etc/nginx/sites-enabled/astroapp-https ]]; then
            echo "HTTPS URL: https://$address/ (trust /etc/astroapp/tls/local-ca.crt on the browser device first)."
        fi
    done <<< "$addresses"
fi
