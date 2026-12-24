# Testing the AstroApp WebApp

Run these commands from a source checkout on a development computer. The production installer is intended for the Ubuntu mini PC and changes packages and system services. Source tests and the frontend build can run without those changes.

## Backend

Use Python 3.12 or 3.13.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r server/requirements.lock pytest
PYTHONPATH=server python -m pytest -q server/tests
python -m compileall -q server/astroapp
```

The default suite uses temporary databases and workspaces. Tests that require optional simulator services or a local plate-solving reference can be skipped in a fresh checkout. Read the test's fixtures and prerequisites before enabling optional hardware-adjacent cases. Run mount and accessory logic against fixtures first.

## Frontend

Use Node.js 18 or newer and npm.

```bash
npm --prefix frontend ci
npm --prefix frontend run build
```

The production build includes TypeScript checking. For UI-only iteration, run `cd frontend && ./node_modules/.bin/vite` and use a mocked local API or a development-specific proxy. Keep mock hardware separate from an installed observatory. Check the workspace menu, touch controls, profile drafts and plain HTTP or trusted HTTPS as relevant to your changes.

## Simulated observatory

`tools/indi_simulator.py` provides cameras, a mount, focuser, filter wheel, rotator, power box and cloud sensor without hardware. `tools/solve-field` answers plate solves for its frames.

```bash
python tools/indi_simulator.py &
export PATH="$PWD/tools:$PATH" ASTROAPP_DATA=/tmp/astroapp ASTROAPP_DB=/tmp/astroapp/demo.sqlite3 ASTROAPP_MIN_FREE_GB=1
PYTHONPATH=server python -m astroapp.cli
PYTHONPATH=server python -m uvicorn astroapp.main:app
```

Use it on a development computer only. It listens on the same port as the real INDI service.

## Mini-PC integration

Use a spare rig or arrange an attended test. Verify the driver, controller limits, permissions and actual hardware position first. With authorization for the specific movement, test discovery, one preview per camera, FITS readback, plate-solving and a short centered plan. Test cancelling an exposure and starting another job with the guide camera. For Side by Side, verify that cameras finish their current exposures before the shared dither and that none resume until the dither reaches its configured outcome.

Record software, simulator and real-hardware results separately. See [validation status](VALIDATION_REPORT.md) for the existing evidence.

## Debian package and APT repository

Build and inspect a local `.deb` without installing it on the development machine:

```bash
bash packaging/build-deb.sh
dpkg-deb --info dist-deb/astroapp_*_all.deb
dpkg-deb --contents dist-deb/astroapp_*_all.deb
```

The release workflow builds `Packages` indexes for amd64 and arm64, signs both `Release.gpg` and `InRelease`, and deploys the repository to GitHub Pages. `packaging/build-apt-repo.sh` requires the matching archive signing key and passphrase as environment variables; do not place the private key in the repository. Before enabling an APT source on a host, verify that the Pages deployment completed and that `apt update` accepts its signed `InRelease`.
