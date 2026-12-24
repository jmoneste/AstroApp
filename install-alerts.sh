#!/usr/bin/env bash
# Install a private ntfy server, so phone alerts work on the local network and the hotspot without internet.
set -euo pipefail
cd "$(dirname "$(realpath "$0")")"
if (( EUID != 0 )); then echo "Run sudo bash ./install-alerts.sh" >&2; exit 1; fi
if ! [[ -x /usr/bin/ntfy ]]; then
    fingerprint=55BA774A6F5EE67431E4B6B7CFDB962D4F1EC4AF
    apt-get install -y ca-certificates curl gpg
    staging=$(mktemp -d)
    trap 'rm -rf "$staging"' EXIT
    curl --fail --silent --show-error --location --retry 3 --connect-timeout 15 --max-time 60 \
        https://archive.ntfy.sh/apt/keyring.gpg -o "$staging/key"
    # Trust the repository only if it is signed by the one key published in the ntfy manual.
    found=$(gpg --homedir "$staging" --batch --quiet --show-keys --with-colons "$staging/key" 2>/dev/null |
        awk -F: '$1=="pub"{primary=1;next} $1=="fpr"&&primary{print $10;primary=0}' || true)
    if [[ "$found" != "$fingerprint" ]]; then echo "The ntfy repository key is not the expected one." >&2; exit 1; fi
    install -d -m 0755 /etc/apt/keyrings
    install -m 0644 "$staging/key" /etc/apt/keyrings/ntfy.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/ntfy.gpg] https://archive.ntfy.sh/apt stable main" \
        > /etc/apt/sources.list.d/ntfy.list
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y ntfy
    # The packaged service uses port 80, already owned by AstroApp nginx.
    systemctl disable --now ntfy.service
fi
install -d -m 0755 /etc/astroapp
if [[ ! -e /etc/astroapp/alerts.yml ]]; then
    install -m 0644 packaging/astroapp-alerts.yml /etc/astroapp/alerts.yml
fi
install -m 0644 packaging/astroapp-alerts.service /etc/systemd/system/astroapp-alerts.service
if [[ -d /etc/NetworkManager ]]; then
    # On the hotspot, also answer SERVER-NAME.local for phones that cannot look up .local names themselves.
    install -d -m 0755 /etc/NetworkManager/dnsmasq-shared.d
    printf 'address=/%s.local/10.42.0.1\n' "$(hostname -s)" > /etc/NetworkManager/dnsmasq-shared.d/astroapp.conf
fi
systemctl daemon-reload
systemctl enable astroapp-alerts
systemctl restart astroapp-alerts
if ! curl --retry 15 --retry-delay 1 --retry-all-errors --connect-timeout 2 --max-time 3 -fsS -o /dev/null http://127.0.0.1:2586/v1/health; then
    echo "The alert service did not start. See: sudo journalctl -u astroapp-alerts -n 50" >&2
    exit 1
fi
if command -v ufw >/dev/null && ufw status | grep -q '^Status: active'; then
    echo "The Ubuntu firewall is on. Let phones reach the alerts with: sudo ufw allow 2586/tcp"
fi
echo "Phone alerts are ready at http://$(hostname -s).local:2586. Finish in AstroApp under Settings > Automation."
