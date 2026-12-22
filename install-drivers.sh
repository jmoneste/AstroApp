#!/usr/bin/env bash
set -Eeuo pipefail
umask 022
cd "$(dirname "$(realpath "$0")")"
if (( EUID != 0 )); then
    echo "Run sudo bash ./install-drivers.sh" >&2
    exit 1
fi
getent passwd astroapp >/dev/null || { echo "Install AstroApp first." >&2; exit 1; }
exec 9>/run/lock/astroapp-indi-install.lock
flock -n 9
. /etc/os-release
suite=${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}
arch=$(dpkg --print-architecture)
drivers=(indiserver indi_asi_ccd indi_asi_focuser indi_asi_wheel indi_asi_rotator indi_playerone_ccd
        indi_toupcam_ccd indi_toupcam_wheel indi_svbony_ccd indi_svbonycam_ccd indi_qhy_ccd indi_terrans_powerboxgo_v2 indi_wandererbox_pro_v3
    indi_canon_ccd indi_nikon_ccd indi_sony_ccd
    indi_playerone_wheel indi_myfocuserpro2_focus indi_lx200_OnStep indi_lx200am5 indi_eqmod_telescope)
check_drivers() {
    local driver
    for driver in "${drivers[@]}"; do
        [[ -x "/usr/bin/$driver" ]] || return 1
    done
    # A present binary can still be unable to load due to a mismatched INDI
    # library (for example when third-party driver packages were upgraded alone).
    if ldd -r /usr/bin/indi_eqmod_telescope 2>&1 | grep -E 'undefined symbol|not found' >/dev/null; then
        return 1
    fi
}
if ! check_drivers; then
    if [[ "$suite" != resolute || ( "$arch" != amd64 && "$arch" != arm64 ) ]]; then
        echo "The current automatic INDI package path targets Ubuntu 26.04 amd64 and arm64. For this system, install the full driver list in DEVICE_SUPPORT.md first." >&2
        exit 1
    fi
    apt-get update
    apt-get install -y --no-install-recommends gnupg ca-certificates curl
    fingerprint=F81D4F8C16975C8882D7B38333E72D44A5F2E962
    keydir=$(mktemp -d)
    trap 'rm -rf "$keydir"' EXIT
    curl -fsSL --max-time 30 "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x$fingerprint" -o "$keydir/key.asc"
    actual=$(gpg --batch --with-colons --show-keys "$keydir/key.asc" |
        awk -F: '$1=="pub" {pub++} $1=="fpr" && !fpr {fpr=$10} END {if(pub==1) print fpr}')
    [[ "$actual" == "$fingerprint" ]] || { echo "Unexpected INDI package signing key." >&2; exit 1; }
    install -d -m 0755 /etc/apt/keyrings
    install -m 0644 "$keydir/key.asc" /etc/apt/keyrings/astroapp-indi.asc
    printf 'deb [arch=%s signed-by=/etc/apt/keyrings/astroapp-indi.asc] https://ppa.launchpadcontent.net/mutlaqja/ppa/ubuntu %s main\n' "$arch" "$suite" > /etc/apt/sources.list.d/astroapp-indi.list
    apt-get update
    apt-get install -y --no-install-recommends indi-bin indi-3rdparty-drivers libindi1 libindi-dev libindi-data
fi
check_drivers || { echo "The installed INDI packages do not include the complete equipment driver set." >&2; exit 1; }
if ! command -v gphoto2 >/dev/null; then
    apt-get install -y --no-install-recommends gphoto2
fi
# Build the driver with per-member writes and hardware outlet readback.
if ! command -v g++ >/dev/null || ! command -v patch >/dev/null || ! command -v curl >/dev/null ||
    [[ ! -f /usr/include/libindi/indipowerinterface.h ]]; then
    apt-get install -y --no-install-recommends g++ patch curl libindi-dev
fi
bash packaging/build-terrans-powerbox.sh /usr/local/libexec/astroapp/indi_terrans_powerboxgo_v2
if [[ "${1:-}" == --prepare ]]; then exit 0; fi
if ! systemctl is-active --quiet astroapp-indi && [[ -n $(ss -H -ltn 'sport = :7624') ]]; then
    echo "Another service is already using the INDI port 7624." >&2
    exit 1
fi
install -m 0644 packaging/99-astroapp-astronomy.rules /etc/udev/rules.d/99-astroapp-astronomy.rules
udevadm control --reload
install -m 0644 packaging/astroapp-indi.service /etc/systemd/system/astroapp-indi.service
if ! LC_ALL=C grep -aq 'PlayerOneWheelHotPlugHandler' /usr/bin/indi_playerone_wheel &&
    [[ "$suite" == resolute ]]; then
    if [[ ! -x /usr/local/libexec/astroapp/indi_playerone_wheel ]]; then
        apt-get install -y --no-install-recommends g++ curl libindi-dev
        bash packaging/build-playerone-wheel.sh /usr/local/libexec/astroapp/indi_playerone_wheel
    fi
    install -d -m 0755 /etc/astroapp
    install -m 0644 packaging/playerone-wheel.conf /etc/astroapp/playerone-wheel.env
else
    rm -f /etc/astroapp/playerone-wheel.env
fi
systemctl daemon-reload
previous=0
if systemctl is-active --quiet astroapp-usb; then previous=1; systemctl disable --now astroapp-usb; fi
probe() {
    python3 - <<'PY'
import socket,sys,time
for _ in range(12):
    try:
        with socket.create_connection(("127.0.0.1",7624),timeout=1):
            sys.exit(0)
    except OSError:
        time.sleep(1)
sys.exit(1)
PY
}
if ! systemctl restart astroapp-indi || ! probe; then
    systemctl stop astroapp-indi
    if (( previous )); then systemctl enable --now astroapp-usb; fi
    echo "Local INDI service did not start. Check sudo journalctl -u astroapp-indi." >&2
    exit 1
fi
systemctl enable astroapp-indi
echo "Local device drivers are ready. Open Devices in AstroApp and refresh the list."
