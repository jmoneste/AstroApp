# AstroApp 0.6.1-rc.1

**Release candidate 1** · 24 December 2026

AstroApp 0.6.1-rc.1 brings the current integrated observatory workflow together for Ubuntu mini PCs. It is intended for hands-on evaluation before a stable release. Hardware behavior still depends on the installed INDI driver, device firmware, USB topology and the specific equipment configuration.

## Highlights

- **Local observatory control:** Manage locally attached INDI cameras, mounts, focusers, filter wheels, rotators, guide cameras and supported power devices from a responsive browser interface.
- **Imaging profiles:** Save and reuse the telescope, optical train, location, equipment assignments and acquisition preferences in a profile shared across browsers.
- **Side-by-side imaging:** Acquire with up to three main cameras, keep per-camera capture settings and previews, and coordinate shared mount operations and dithering.
- **Planning and acquisition:** Search Messier, NGC, IC, Caldwell and Sharpless objects; assess visibility; frame targets and mosaics; then send targets into Quick Run or Session Planner. Acquisition jobs continue on the server if a browser disconnects.
- **Pointing and alignment:** GoTo, plate-solve centering, camera-angle comparison, manual and automatic polar alignment, and mount sync controls.
- **Focus and guiding:** Manual focus, autofocus and refocus triggers; native INDI guiding with multi-star recovery, calibration, correction graphs, dithering controls and saved guiding profiles.
- **Planetary, lunar and solar video:** Capture SER video, select supported camera resolutions and ROI, use visual tracking and centering tools, and select the appropriate mount tracking mode. Solar controls require the explicit safety acknowledgment.
- **Calibration and analysis:** Automated flat exposure measurement, calibration-frame capture, camera offset calculation, equipment-based sampling and guidescope calculations, and exposure analysis.
- **Image and storage tools:** Full-resolution FITS storage, JPEG previews and histograms, gallery and file operations, USB transfer progress, transfer cancellation and safe eject.
- **Observatory utilities:** Optional local sky-cache use, Clear Outside forecast, comet lookup, network switching, hotspot support, alerts and diagnostics.

## Installation and upgrade

Follow [INSTALLATION.md](INSTALLATION.md) for supported Ubuntu releases, prerequisites, permissions and first-run setup. On a fresh host, the installer asks which optional system permissions and services to enable. If a permission is declined, the corresponding feature will be unavailable: device access may require manual permission setup, storage changes may fail, power controls will not work, and optional network/hotspot services will not be installed. The installer records these choices and reuses them for updates.

The repository now includes a Debian package builder and signed APT publication workflow. The APT channel becomes usable only after the maintainer configures the archive key and GitHub Pages and the workflow successfully publishes `dists/stable/InRelease`. Follow the maintainer setup in [INSTALLATION.md](INSTALLATION.md); until publication succeeds, install from the source checkout. Git commit signing and APT archive signing are separate mechanisms.

## Validation

The project includes backend tests, a production frontend build, and INDI simulator support. These validate software paths and simulated protocol behavior; they do not establish compatibility with every physical camera, mount, focuser or accessory. See [TESTING.md](TESTING.md), [VALIDATION_REPORT.md](VALIDATION_REPORT.md) and [DEVICE_SUPPORT.md](DEVICE_SUPPORT.md) for the current test evidence and hardware limitations.

## Known limits

- Device features vary by INDI driver and device firmware; unsupported capabilities are not emulated.
- Hardware listed as supported may still require configuration and real-device validation on the target Ubuntu release and CPU architecture.
- Offline sky imagery requires the user to download and configure a compatible cache separately.
- Solar imaging requires suitable certified filtration and the required in-app acknowledgment.
- This is a release candidate. Back up the database, configuration and image library before upgrading.

## Documentation

- [Installation and permissions](INSTALLATION.md)
- [Supported devices and drivers](DEVICE_SUPPORT.md)
- [Operator manual](frontend/src/manual.md)
- [Validation report](VALIDATION_REPORT.md)
- [Contributor guide](CONTRIBUTING.md)
