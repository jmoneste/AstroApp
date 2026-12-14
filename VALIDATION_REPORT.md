# AstroApp validation status

## Current WebApp

AstroApp is under attended testing on an Ubuntu mini PC. The current installer and WebApp use local INDI and the integrated guider. Older entries below document the previous implementations and their test environment.

- Software validation covers coordinated capture, synchronized dithering, FITS/JPEG generation and readback, guide calibration calculations, scheduling, local solving, and hardware and transport error handling through the project's tests.
- Live OnStep checks included connection, four directions of manual motion, release and lost-heartbeat stopping, a GoTo near the calibration position, rate selection and guide pulses on both axes.
- The mini-PC trial used ZWO and Player One equipment in selected capture runs. A completed guide calibration and saved light frames are useful coverage for that rig, but a trial also showed an inter-frame settlement timeout. Models, meridian flips, different wheel and rotator combinations, ARM64 hardware and all unattended recovery scenarios require separate confirmation.
- A production build and a simulator or mocked run do not substitute for physical-device validation. See [supported equipment](DEVICE_SUPPORT.md) and [test instructions](TESTING.md).

---

## Historical reports

# AstroApp validation report

Development snapshot `0.2.0-dev` on the x86-64 Ubuntu-derived development host. The final integrated run passed all 24 tests, including the opt-in official simulator and offline plate-solver tests.

## Software validation

- Backend syntax compilation and `pip check` passed. Pinned Ubuntu 24.04 Python 3.12 dependency wheels resolved for amd64 and arm64. The running development interpreter was Python 3.13.
- TypeScript and the production Vite build passed. A clean npm lockfile installation and build also passed.
- Integrated tests exercised schema initialization and migrations, password hashing and authentication, session revocation, viewer/operator permissions, same-origin enforcement, authenticated WebSockets, Alpaca transactions and protocol errors, scheduled job persistence, restart failure reconciliation, burst camera capture, atomic unsigned FITS readback, asynchronous JPEG, Bayer phase, optics equations, sampled image measurements, exposure threshold, celestial visibility, spherical polar fitting and tangent-plane mosaic geometry.
- Playwright exercised navigation at 1440×900, 1024×770 and 430×932 without page-level horizontal overflow. Catalog search and visibility calculation worked. Authenticated status messages arrived on new WebSockets after navigation between workspaces.
- NGINX configuration passed `nginx -t` using the packaged binary and temporary loopback ports. The installation site's default port 80 could not be bound inside the development sandbox. `systemd-analyze verify` passed with the working development interpreter substituted for the deployment path. All six shell scripts passed Bash syntax checks.

## Official simulator validation

ASCOM Initiative Alpaca Simulators v0.4.0 running on loopback enumerated all ten device categories. An integrated browser API test connected to simulator camera 0, queued a light exposure, archived the result, downloaded a readable FITS and disconnected. Mock HTTP tests separately verified both ImageBytes and JSON image decoding and unsigned 16-bit storage. No simulator assets or endpoints ship in the app.

For a repeat test, start the official simulator on loopback, then run:

```sh
ASTROAPP_TEST_SIMULATOR=http://127.0.0.1:5000 PYTHONPATH=server .venv/bin/pytest -q server/tests
```

The opt-in camera test checks the official simulator identity before issuing camera commands. ConformU was not run. [Official ASCOM Alpaca Simulators](https://github.com/ASCOMInitiative/ASCOM.Alpaca.Simulators).

## Known astronomical reference

Astrometry.net 0.97 with Tycho-2 indexes solved upstream `demo/apod4.jpg` converted to FITS through the authenticated AstroApp plate-solving route. The result was centered at approximately RA 187.1776° and Dec +56.7123°, with negative parity. The test verifies coordinates against the known field and confirms the WCS result was stored. The plate solver and indexes ran locally without a remote solve service. [Astrometry.net reference and demo workflow](https://github.com/dstndstn/astrometry.net/blob/main/doc/readme.rst).

The opt-in test uses `ASTROAPP_TEST_SOLVER_REFERENCE` pointing to that grayscale FITS and optionally `ASTROAPP_SOLVER_CONFIG` pointing to a local index configuration. The supplied Tycho-2 scales address the broad reference field. Narrow imaging rigs may require other index sets.

## Documentation and physical hardware

The Alpaca discovery, management and device member implementations were checked against ASCOM documentation. The hardware compatibility matrix catalogs driver candidates and the required bridge and ownership checks. No listed camera, mount, focuser, guide camera, roof or safety device was moved or operated physically. No real driver bridge, guiding setup, end-to-end Ubuntu 24.04 installation, service boot, full HTTPS setup, or unattended observatory workflow was validated. [ASCOM master interfaces](https://ascom-standards.org/newdocs/).

The current implementation has no automated mount motion, autofocus, live guiding, meridian flip, safety preemption or whole-session shutdown. The [implementation checklist](IMPLEMENTATION_CHECKLIST.md) tracks all outstanding requirements.

## Installer update in 0.2.1-dev

The Ubuntu version gate was replaced with runtime checks. The package's prebuilt frontend avoids a Node.js dependency on the server. The installer can provision an isolated CPython 3.12 runtime through a hash-verified uv bootstrap when the host Python is outside the tested range. The managed runtime was exercised on x86-64. It installed the locked wheels, passed the dependency check, created the SQLite schema and imported the FastAPI app. Fresh systemd deployments on separate Ubuntu releases and ARM64 runtime execution remain unverified.

## Framing and mount workflows in 0.3.0-dev

The final integrated suite passed 31 tests, including official ASCOM simulator camera acquisition and offline solving of the known astronomical field. The automatic mount sequences were tested with fixtures, including two mosaic pointings with slew, probe, solve and science exposure at each pointing, polar RA steps, Sun and altitude checks, and a busy-guider interlock. No automated test sent a movement command to physical equipment.

Browser checks exercised equipment-driven calculations, DMS inputs, diagnostics, the framing-to-planner handoff and four dotted mosaic outlines on a phone-sized viewport. A live DSS survey JPEG loaded through the AstroApp route. PHD2's Ubuntu 24.04 amd64 package was downloaded and checked against the published SHA-256. Full Ubuntu provisioning, headless guiding, and the new mount workflows with physical equipment remain unverified.

## ZWO and Player One USB drivers in 0.3.1-dev

The shipped build recipe fetched the pinned AlpacaPi revision and hash-checked both vendors' SDK files, then compiled the driver host and its five USB backends on x86-64. Dynamic linking resolved all five SDK libraries. The built process started on loopback with no supported USB devices attached. The real server returned Alpaca management API v1 and its device list through the authenticated AstroApp endpoint. The suite passed 31 tests with the native management test enabled and the separate official-simulator and offline-solver opt-in tests skipped for that run. Simulated accessory requests verified the focuser travel boundary and filter slot range. The build and service integration were validated on the development host. Physical devices, a fresh Ubuntu deployment, and ARM64 execution remain unverified.

## Local INDI backend in 0.4.0-dev

The integration tests exercised discovery, connection, an exposure, and unsigned FITS readback through a real local INDI CCD simulator. The test suite also checked the offline plate-solving path, mount-workflow fixtures and accessory commands. Ubuntu 26.04 package availability was checked against the INDI PPA for amd64 and arm64. The amd64 INDI core and third-party driver packages were SHA-256 checked and their contents inspected for all nine hardware executables. This host used Ubuntu-derived INDI 1.9.9 for the simulator because the Ubuntu 26.04 INDI packages require the newer Ubuntu glibc. The complete Ubuntu 26.04 systemd installation and physical camera, mount, EAF, EFW and CAA operation remain unverified. The existing installations at network addresses were left in place during validation.

## Acquisition and equipment update in 0.4.1-dev

The production frontend build includes TypeScript validation. The integrated
suite exercises the loopback INDI CCD Simulator, FITS/JPEG readback, an offline
Astrometry.net solve against APOD4, and instrumented multi-panel mount workflow
logic. Regression tests cover opening FITS files across storage root changes,
hiding completed activity while preserving frames, offline catalog visibility,
offset histogram selection and calibration-based exposure measurements. Sensor
calibration regression inputs are generated FITS fixtures. They establish the
software behavior only.

Physical ZWO/Player One cooler telemetry, OnStep serial connection state,
GPS fixes, removable-drive permissions and mount motion need checks on the
target Ubuntu server with the intended hardware. Camera specifications are
backfilled for verified entries in the supplied equipment list. HCG defaults
are populated where a vendor value was verified. No complete vendor product
catalog is included.

## HTTPS, mount controls and storage in 0.4.3-dev

The HTTPS configuration passed NGINX validation and a local curl connection
verified a served certificate against the generated local CA. The target host
responded over HTTP on 192.168.0.132 and refused TCP connections to ports 22 and
443 before this update. The target machine was unavailable for administrative
inspection or deployment. Regression tests cover disk reconciliation and image
deletion, and guarded GoTo dispatch against an instrumented mount. No physical
mount movements or focuser tests were performed.

### Rig controls and PHD2

The production frontend built successfully. The backend suite passed 52 tests with two skips, including checks that guiding rejects a mismatched camera profile and that manual dithering is blocked during acquisition. On the Ubuntu mini PC, AstroApp and PHD2 started as systemd services. The local PHD2 API reported its stopped state, supported exposures and calibration status. The AstroApp guiding endpoint returned HTTP 401 without authentication, and the LAN could not connect directly to PHD2 port 4400. No hardware slew, CAA rotation, calibration, guiding or dither was run.
