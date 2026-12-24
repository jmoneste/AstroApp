#!/usr/bin/env bash
# Install Tailscale from its official Ubuntu repository for private remote access.
set -euo pipefail
if (( EUID != 0 )); then echo "Run sudo bash ./install-vpn.sh" >&2; exit 1; fi
. /etc/os-release
suite=${UBUNTU_CODENAME:-${VERSION_CODENAME:?}}
if ! command -v tailscale >/dev/null; then
    staging=$(mktemp -d)
    trap 'rm -rf "$staging"' EXIT
    base=https://pkgs.tailscale.com/stable/ubuntu
    curl --fail --silent --show-error --location --retry 3 "$base/$suite.noarmor.gpg" -o "$staging/key"
    curl --fail --silent --show-error --location --retry 3 "$base/$suite.tailscale-keyring.list" -o "$staging/list"
    install -m 0644 "$staging/key" /usr/share/keyrings/tailscale-archive-keyring.gpg
    install -m 0644 "$staging/list" /etc/apt/sources.list.d/tailscale.list
    apt-get update
    apt-get install -y tailscale
fi
systemctl enable --now tailscaled
echo "VPN installed. Open Settings > Network > Remote access in AstroApp to sign in."
