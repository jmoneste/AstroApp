# Native guiding implementation status

AstroApp uses its existing local INDI device manager. A native guide session owns one guide camera and sends timed pulses through the selected mount. The profile and calibration persist in SQLite. Browser sessions can come and go while acquisition continues on the server.

## Feature status

| Feature | Status |
|---|---|
| Browser profile creation and settings | Implemented and deployed |
| Live guide frames, manual star selection, automatic single-star and multi-star tracking | Implemented and deployed |
| Guide live view zoom, scroll to pan, full screen and display stretch | Implemented and deployed. Preview adjustments leave the scientific data unchanged |
| Automatic calibration and entry of measured calibration samples | Implemented and deployed |
| RA and DEC calibration pulse calculator | Reads camera pixel size, mount declination and guide rate. The operator can set the rates independently |
| Guide dark collection, master FITS export and automatic defective-pixel correction | Implemented and deployed with camera/exposure matching |
| Full-frame and guide camera ROI | Implemented and deployed. ROI coordinates and size use unbinned sensor pixels |
| Hysteresis, resist switch, low-pass, proportional and harmonic predictive corrections | Implemented and deployed |
| Profile calibration reuse, declination scaling and pier-side invalidation | Implemented and deployed |
| Session Planner and Quick Run guiding, dither barriers and settling (including Side by Side) | Implemented and deployed |
| Plot, RMS, guide-star measurements, calibration samples, FITS frame and CSV export | Implemented and deployed |
| Synthetic guide images and mount response | Automated tests recover calibrated axes and correct injected drift |
| ZWO AM5 INDI pulse properties | Read back on the live server. No physical pulse or slew was issued |
| Guide dark FITS import, manual bad-pixel editing and assisted calibration tools | Outstanding |
| Optional DEC backlash measurement, manual pulses, drift assistant and candidate RA period | Implemented and deployed. Physical validation pending |
| Calibration assistant return to original target, advanced alignment utilities, interactive simulator, advanced dither patterns and units, persistent calibration history and bookmark/comet tools | Outstanding |
| Production cutover | Native API and SQLite migration verified at 192.168.0.128. Physical guiding tests remain outstanding |

The live AstroApp uses native guiding. The legacy external service is disabled. A pre-cutover backup was taken on the server. The software suite reports 79 passed and 2 skipped.

## Workspace files

- `server/astroapp/guiding.py` and `guide_measurements.py` implement session control and image measurements.
- `server/astroapp/local_indi.py`, `acquisition.py`, `mount_workflows.py`, `meridian.py`, `profiles.py`, `astronomy.py` and `main.py` integrate device ownership, acquisition, diagnostics and shutdown.
- `migrations/013-native-guiding.sql` adds guiding profiles, calibration, session and sample data.
- `frontend/src/guiding.tsx`, `acquisition.tsx`, `help.tsx` and `style.css` provide the browser controls.
- `server/tests/test_guiding.py`, `test_mount_workflows.py` and `test_acquisition.py` cover measured geometry, simulator behavior, and coordination.
- `install.sh`, `README.md` and `USER_GUIDE.md` describe the native service and upgrade behavior.
