# AstroApp

AstroApp is a local astrophotography controller for an Ubuntu mini PC. It grew out of a practical need to run a side-by-side rig from a phone, tablet or laptop, keep multiple cameras exposing together, and dither their shared mount only when every camera is ready. It brings target planning, framing, focusing, guiding and image acquisition into one browser workspace.

**Status** · Under active test on an Ubuntu mini PC with real equipment. Hardware support depends on the INDI driver, firmware and USB configuration. See [device support](DEVICE_SUPPORT.md) and [validation status](VALIDATION_REPORT.md).

## What you can do

- **Control a local imaging rig.** Discover attached USB and serial devices, assign them to a profile, and manage cameras, mounts, EAFs, CAAs, EFWs, guide cameras and supported powerboxes. The mini PC talks directly to INDI drivers on loopback.
- **Acquire with up to three cameras side by side.** Keep camera-specific settings and images, view each camera's preview and histogram, and coordinate shared mount actions and synchronized dithers.
- **Plan the night.** Search Messier, NGC, IC and Caldwell objects, calculate visibility and Moon separation, frame single panels or mosaics, and send them to Session Planner. Store and exchange compatible project JSON.
- **Point and verify.** Use GoTo, plate-solve centering, a measured camera-angle overlay, automatic or manual polar alignment and supported rotator controls. Use the optional local N.I.N.A. survey cache when offline.
- **Focus, guide and automate.** Use manual focus, autofocus and configured refocus triggers. Native INDI guiding includes multi-star recovery, backlash-aware calibration, per-axis correction plots, dark libraries, dither settlement and automatic DEC reversal after meridian flips. Quick Run and Session Planner execute on the mini PC after the browser disconnects, with meridian countdown and completion status in the acquisition queue.
- **Capture planetary, lunar and solar video.** Record SER from a streaming-capable INDI camera, use native or cropped frames, and point using site-aware offline JPL ephemerides, plate-solve-assisted planetary GoTo and disk or limb visual centering. Solar mode requires explicit filter acknowledgment.
- **Work anywhere.** Switch Wi-Fi networks from the browser. With no network in range, the server creates its own hotspot.
- **Leave it running.** Stop and park on unsafe weather or low voltage, continue after a short restart, and get phone alerts.
- **Capture scientific data.** Save full-resolution FITS locally, inspect JPEG previews and linear ADU histograms, build calibration frames, and copy or move files to USB with progress and safe eject.
- **Analyze your setup.** Use equipment-linked sampling and guidescope calculators with saved reducer, Barlow and HyperStar configurations, automatic offset measurement, a measured exposure estimate and offline plate solving. Online comet lookup, DSS images and Clear Outside forecasts are optional.

- Profiles
  
![Profiles](docs/screenshots/profiles.jpg)


- Three Point Polar aligment

![3PPA](docs/screenshots/polar-alignment.jpg)

## Start here

1. Read [requirements and installation](INSTALLATION.md) to prepare Ubuntu, provision the services, sign in and set up a first profile.
2. Check the [currently supported drivers and devices](DEVICE_SUPPORT.md), including when an SDK or USB serial configuration is needed.
3. Follow the [operator manual](frontend/src/manual.md), also available under **Help** in the WebApp.
4. For remote sites, follow the [N.I.N.A. cache download and offline setup](INSTALLATION.md#optional-offline-nina-sky-cache). The sky cache is downloaded separately.

The installer is interactive on a fresh host and prints the LAN URL. Start from your checkout of this repository on the mini PC:

```bash
sudo bash ./install.sh
```

The web application uses FastAPI, React, SQLite, INDI and local Astrometry.net. Normal acquisition runs on the server using locally attached equipment. An always-on graphical desktop is unnecessary.

## Work on AstroApp

Contributions are welcome. Reproductions from different cameras, drivers, tablets and Ubuntu systems help establish where the current workflow works and where it needs changes.

- [Contributor setup, workflow and reporting guidelines](CONTRIBUTING.md)
- [Running tests and builds](TESTING.md)
- [Current architecture and code layout](ARCHITECTURE.md)
- [Contributors](CONTRIBUTORS.md)
- [Third-party notices](THIRD_PARTY_LICENSES.md)
