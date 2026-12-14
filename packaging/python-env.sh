#!/usr/bin/env bash

create_astroapp_venv() {
    local release_dir=$1
    local candidate
    for candidate in /usr/bin/python3 /usr/bin/python3.12 /usr/bin/python3.13; do
        if [[ -x "$candidate" ]] && "$candidate" -c 'import ensurepip, sys; sys.exit(sys.version_info[:2] not in ((3, 12), (3, 13)))' 2>/dev/null; then
            "$candidate" -m venv "$release_dir/venv"
            return
        fi
    done

    create_managed_astroapp_venv "$release_dir"
}

create_managed_astroapp_venv() {
    local release_dir=$1
    echo "Installing an AstroApp-local Python 3.12 runtime."
    /usr/bin/python3 -m venv "$release_dir/.bootstrap"
    "$release_dir/.bootstrap/bin/python" -m pip install --disable-pip-version-check \
        --only-binary=:all: --require-hashes -r "$release_dir/packaging/uv-bootstrap.lock"
    UV_PYTHON_INSTALL_DIR="$release_dir/python" "$release_dir/.bootstrap/bin/uv" --no-config \
        venv --managed-python --python 3.12 --seed "$release_dir/venv"
}
