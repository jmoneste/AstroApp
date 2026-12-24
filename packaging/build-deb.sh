#!/usr/bin/env bash
set -Eeuo pipefail

repo_root=$(cd "$(dirname "$(realpath "$0")")/.." && pwd)
version=${1:-}
output_dir=${2:-"$repo_root/dist-deb"}

if [[ -z "$version" ]]; then
    version=$(python3 - "$repo_root/server/astroapp/__init__.py" <<'PY'
import ast
import pathlib
import sys
module = ast.parse(pathlib.Path(sys.argv[1]).read_text())
for item in module.body:
    if isinstance(item, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__version__" for t in item.targets):
        print(ast.literal_eval(item.value))
        break
else:
    raise SystemExit("Could not find astroapp.__version__")
PY
)
fi

# Debian sorts a tilde before the final version, so 0.6.1~rc1 upgrades cleanly
# to 0.6.1 when the stable release is published.
deb_version=${version//-rc./~rc}
if [[ ! "$deb_version" =~ ^[0-9][-0-9A-Za-z.+:~]*$ ]]; then
    echo "Invalid Debian package version: $deb_version" >&2
    exit 2
fi

if [[ ! -s "$repo_root/frontend/dist/index.html" ]]; then
    echo "Building the production frontend..."
    npm --prefix "$repo_root/frontend" ci --ignore-scripts
    npm --prefix "$repo_root/frontend" run build
fi

mkdir -p "$output_dir"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
root="$work/package"
install -d "$root/DEBIAN" "$root/usr/bin" "$root/usr/share/astroapp/frontend"

for item in server migrations packaging catalogs; do
    cp -a "$repo_root/$item" "$root/usr/share/astroapp/"
done
cp -a "$repo_root/frontend/src" "$repo_root/frontend/public" "$repo_root/frontend/package.json" \
    "$repo_root/frontend/package-lock.json" "$repo_root/frontend/dist" "$root/usr/share/astroapp/frontend/"
for item in install.sh install-drivers.sh install-narrow-indexes.sh configure-storage.sh \
    install-vpn.sh install-alerts.sh update.sh uninstall.sh backup.sh restore.sh diagnostics.sh; do
    install -m 0755 "$repo_root/$item" "$root/usr/share/astroapp/$item"
done
install -m 0644 "$repo_root/README.md" "$repo_root/INSTALLATION.md" "$repo_root/DEVICE_SUPPORT.md" \
    "$root/usr/share/astroapp/"
for notes in "$repo_root"/RELEASE_NOTES*.md; do
    [[ -f "$notes" ]] && install -m 0644 "$notes" "$root/usr/share/astroapp/"
done

cat > "$root/DEBIAN/control" <<EOF
Package: astroapp
Version: $deb_version
Section: science
Priority: optional
Architecture: all
Maintainer: AstroApp contributors <26974441+jmoneste@users.noreply.github.com>
Depends: bash, coreutils, dpkg, systemd
Description: local astrophotography observatory controller
 Browser-based DSO and planetary capture, equipment control, planning,
 guiding, focus, calibration and FITS storage for Ubuntu observatories.
EOF

cat > "$root/DEBIAN/postinst" <<'POSTINST'
#!/bin/bash
set -e
if [ "$1" = configure ]; then
    if [ -f /etc/astroapp/astroapp.env ] && [ -f /etc/astroapp/install-permissions.conf ]; then
        # Existing installations have saved all installer choices. Apply the
        # packaged version transactionally and let install.sh health-check it.
        exec bash /usr/share/astroapp/install.sh
    fi
    cat <<'MESSAGE'
AstroApp package files are installed. To configure this fresh server, run:
  sudo astroapp-install
The installer will ask which system permissions and optional services to enable.
MESSAGE
fi
exit 0
POSTINST
chmod 0755 "$root/DEBIAN/postinst"

cat > "$root/DEBIAN/prerm" <<'PRERM'
#!/bin/bash
set -e
if [ "$1" = remove ] && [ -x /usr/share/astroapp/uninstall.sh ]; then
    bash /usr/share/astroapp/uninstall.sh
fi
exit 0
PRERM
chmod 0755 "$root/DEBIAN/prerm"

cat > "$root/usr/bin/astroapp-install" <<'INSTALLER'
#!/usr/bin/env bash
set -euo pipefail
if (( EUID != 0 )); then
    echo "Run sudo astroapp-install" >&2
    exit 1
fi
exec bash /usr/share/astroapp/install.sh "$@"
INSTALLER
chmod 0755 "$root/usr/bin/astroapp-install"

deb="$output_dir/astroapp_${deb_version}_all.deb"
dpkg-deb --root-owner-group --build "$root" "$deb" >/dev/null
dpkg-deb --info "$deb" | sed -n '1,18p'
sha256sum "$deb" > "$deb.sha256"
echo "Built $deb"
