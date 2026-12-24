#!/usr/bin/env bash
set -euo pipefail
if (( EUID != 0 )); then echo "Run sudo ./uninstall.sh" >&2; exit 1; fi
if [[ -f /etc/systemd/system/astroapp.service ]]; then
    systemctl disable --now astroapp
    rm -f /etc/systemd/system/astroapp.service
    systemctl daemon-reload
fi
if [[ -f /etc/systemd/system/astroapp-indi.service ]]; then
    systemctl disable --now astroapp-indi
    rm -f /etc/systemd/system/astroapp-indi.service
    systemctl daemon-reload
fi
if [[ -f /etc/systemd/system/astroapp-phd2.service ]]; then
    systemctl disable --now astroapp-phd2
    rm -f /etc/systemd/system/astroapp-phd2.service
    systemctl daemon-reload
fi
if [[ -L /etc/nginx/sites-enabled/astroapp-https ]]; then
    unlink /etc/nginx/sites-enabled/astroapp-https
fi
if [[ -L /etc/nginx/sites-enabled/astroapp ]]; then
    unlink /etc/nginx/sites-enabled/astroapp
    nginx -t
    systemctl reload nginx
fi
if [[ -f /etc/systemd/system/astroapp-usb@.service ]]; then
    rm -f /etc/udev/rules.d/99-astroapp-usb.rules
    udevadm control --reload-rules
    systemctl stop 'astroapp-usb@*.service'
    rm -f /etc/systemd/system/astroapp-usb@.service /usr/local/libexec/astroapp-usb-mount
    systemctl daemon-reload
fi
for timer in astroapp-backup astroapp-certificate; do
    if [[ -f "/etc/systemd/system/$timer.timer" ]]; then
        systemctl disable --now "$timer.timer"
        rm -f "/etc/systemd/system/$timer.timer"
    fi
done
rm -f /etc/systemd/system/astroapp-maintenance@.service /usr/local/libexec/astroapp-maintenance
if [[ -f /etc/systemd/system/astroapp-network.service ]]; then
    systemctl disable --now astroapp-network
    rm -f /etc/systemd/system/astroapp-network.service /usr/local/libexec/astroapp-network
    nmcli connection delete uuid 5f0c3f4e-6a0e-4b52-9a39-a57f0a44c0de >/dev/null 2>&1 || true
    rm -rf /var/lib/astroapp-network
    systemctl daemon-reload
fi
if [[ -f /etc/systemd/system/astroapp-alerts.service ]]; then
    systemctl disable --now astroapp-alerts
    rm -f /etc/systemd/system/astroapp-alerts.service /etc/NetworkManager/dnsmasq-shared.d/astroapp.conf
    rm -rf /var/lib/astroapp-alerts
    systemctl daemon-reload
fi
rm -f /etc/sudoers.d/astroapp-poweroff /etc/sudoers.d/astroapp-storage /usr/local/libexec/astroapp-storage-prepare
rm -f /etc/sudoers.d/astroapp-usb-eject /usr/local/libexec/astroapp-usb-eject
echo "AstroApp is disabled. Releases, configuration, database and images are preserved."
