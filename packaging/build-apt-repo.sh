#!/usr/bin/env bash
set -Eeuo pipefail

repo_root=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
deb=${1:?Usage: build-apt-repo.sh PACKAGE.deb OUTPUT_DIRECTORY}
output=${2:?Usage: build-apt-repo.sh PACKAGE.deb OUTPUT_DIRECTORY}
: "${ASTROAPP_APT_SIGNING_KEY:?Set ASTROAPP_APT_SIGNING_KEY to an ASCII-armored private key}"
: "${ASTROAPP_APT_SIGNING_PASSPHRASE:?Set ASTROAPP_APT_SIGNING_PASSPHRASE}"

[[ -f "$deb" ]] || { echo "Package not found: $deb" >&2; exit 2; }
[[ -s "$repo_root/packaging/astroapp-archive-key.asc" ]] || {
    echo "Missing packaging/astroapp-archive-key.asc. Create the archive key first." >&2
    exit 2
}

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export GNUPGHOME="$work/gnupg"
install -d -m 0700 "$GNUPGHOME"
printf '%s\n' "$ASTROAPP_APT_SIGNING_KEY" | gpg --batch --import >/dev/null 2>&1
private_fpr=$(gpg --batch --with-colons --list-secret-keys | awk -F: '$1 == "fpr" {print $10; exit}')
public_fpr=$(gpg --batch --with-colons --show-keys "$repo_root/packaging/astroapp-archive-key.asc" | awk -F: '$1 == "fpr" {print $10; exit}')
if [[ -z "$private_fpr" || "$private_fpr" != "$public_fpr" ]]; then
    echo "The configured APT signing secret does not match the published public key." >&2
    exit 1
fi

rm -rf "$output"
install -d "$output/dists/stable/main/binary-amd64" "$output/dists/stable/main/binary-arm64" \
    "$output/pool/main/a/astroapp"
install -m 0644 "$deb" "$output/pool/main/a/astroapp/"
install -m 0644 "$repo_root/packaging/astroapp-archive-key.asc" "$output/astroapp-archive-key.asc"

for arch in amd64 arm64; do
    dpkg-scanpackages --arch "$arch" "$output/pool" /dev/null \
        > "$output/dists/stable/main/binary-$arch/Packages"
    gzip -9n -c "$output/dists/stable/main/binary-$arch/Packages" \
        > "$output/dists/stable/main/binary-$arch/Packages.gz"
done

apt-ftparchive \
    -o APT::FTPArchive::Release::Origin="AstroApp" \
    -o APT::FTPArchive::Release::Label="AstroApp" \
    -o APT::FTPArchive::Release::Suite="stable" \
    -o APT::FTPArchive::Release::Codename="stable" \
    -o APT::FTPArchive::Release::Architectures="amd64 arm64" \
    -o APT::FTPArchive::Release::Components="main" \
    -o APT::FTPArchive::Release::Description="AstroApp Ubuntu packages" \
    release "$output/dists/stable" > "$output/dists/stable/Release"

pass_file="$work/passphrase"
printf '%s' "$ASTROAPP_APT_SIGNING_PASSPHRASE" > "$pass_file"
chmod 0600 "$pass_file"
gpg --batch --yes --pinentry-mode loopback --passphrase-file "$pass_file" \
    --local-user "$private_fpr" --armor --detach-sign \
    --output "$output/dists/stable/Release.gpg" "$output/dists/stable/Release"
gpg --batch --yes --pinentry-mode loopback --passphrase-file "$pass_file" \
    --local-user "$private_fpr" --clearsign \
    --output "$output/dists/stable/InRelease" "$output/dists/stable/Release"

echo "APT repository built and signed with $private_fpr"
