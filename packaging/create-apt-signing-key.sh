#!/usr/bin/env bash
set -Eeuo pipefail

repo_root=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
key_home="${HOME:?HOME must be set}/.local/share/astroapp/apt-signing"
install -d -m 0700 "$key_home"
if [[ -e "$key_home/private.asc" || -e "$key_home/passphrase" ]]; then
    echo "An exported private key already exists under $key_home; refusing to replace it." >&2
    exit 1
fi

passphrase=$(openssl rand -hex 32)
printf '%s' "$passphrase" > "$key_home/passphrase"
chmod 0600 "$key_home/passphrase"

key_home_gnupg="$key_home/gnupg"
install -d -m 0700 "$key_home_gnupg"
export GNUPGHOME="$key_home_gnupg"
gpg --batch --pinentry-mode loopback --passphrase-file "$key_home/passphrase" \
    --quick-generate-key "AstroApp APT Archive <astroapp-apt@users.noreply.github.com>" rsa3072 sign 5y
fingerprint=$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1 == "fpr" {print $10; exit}')
gpg --batch --armor --export "$fingerprint" > "$repo_root/packaging/astroapp-archive-key.asc"
gpg --batch --pinentry-mode loopback --passphrase-file "$key_home/passphrase" --armor \
    --export-secret-keys "$fingerprint" > "$key_home/private.asc"
chmod 0600 "$key_home/private.asc"
unset passphrase confirmation
echo "Created APT archive signing key $fingerprint"
echo "Public key: packaging/astroapp-archive-key.asc"
echo "Protected private export: $key_home/private.asc"
echo "Protected passphrase: $key_home/passphrase"
echo "Upload both as GitHub Actions secrets using the commands in INSTALLATION.md. Store the passphrase in a password manager, then remove the local passphrase file."
