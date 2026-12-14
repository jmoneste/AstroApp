# AstroApp implementation checklist

The scope below refers to the Ubuntu web application. Any capability still marked open is required before calling the requested observatory system complete.

| Request section | Implemented | Open |
|---|---|---|
| 1–2. Objective and working rules | Integrated existing web project. Reviewed all 38 supplied reference screenshots. | Complete observatory workflow and production validation. |
| 3. Operating system and architecture | FastAPI, React/TypeScript, SQLite migrations and WebSockets. Ubuntu packaging and local processing. | Fresh Ubuntu deployment verification. SQLAlchemy/Alembic were not adopted. |
| 4. Alpaca architecture | UDP/IPv4 discovery, management enumeration and IDs, explicit multiple endpoints, transactions, error envelopes, camera ImageBytes and JSON, selected telemetry for all ten categories. | Capability discovery and active reconnection for all device classes, installed device bridges and broad control coverage. |
| 5. Priority hardware | Linux driver candidates and ownership constraints documented. | Each physical model, firmware and driver/SDK architecture combination. Persistent physical-instance ownership across bridge processes. |
| 6. Ubuntu installer | Installer, update, uninstall, database backup/restore, diagnostics, isolated release directories, local Tycho-2 packages, catalog and service templates. | Whole installer test on Ubuntu 24.04. Automated driver bridges, PHD2 setup, backups of image files. |
| 7. Web app | Responsive navigation, dark and red display settings, fullscreen, authenticated refresh and real camera cancel. | Remaining workflow tabs, separate persistence of user profiles and large-screen resizable panes. |
| 8. Dashboard and connection | Acquisition history, latest frame, disk space, selected device readings and individual connection. | Rig-wide connection, mount and guiding dashboard telemetry, temperature/cooling/target status summaries and missing quick actions. |
| 9. Rigs and multiple cameras | Concurrent jobs for separately identified cameras, camera-specific settings and folders. | Rig and optical-train profiles, shared mount coordination, alignment offsets and multi-camera centering/dithering. |
| 10. Camera imaging | Capture groups, scheduled start, supported gain/offset, binning, readout, cooling, delays and cancellation. | ROI editing, filter coordination, driver-specific USB settings, separate continuous preview mode and broader camera capability surfacing. |
| 11. Scientific storage | Atomic full-resolution FITS, UTC metadata, camera metadata, native RGGB offsets and configurable roots. | Custom templates, complete instrument/observatory metadata, FITS WCS embedding and broader sensor layouts. |
| 12. JPEG previews | Async reduced JPEG, nonlinear stretch, RGGB debayer, zoomable scroll and crosshair, downloads. | Interactive histogram and star annotation, high-resolution zoom preview and controls for alternate CFA formats. |
| 13. Plate solving | Offline solver, saved exposures and WCS, blind/assisted solve, automated probe exposures and bounded closed-loop centering. | Index management UI and rotator control. |
| 14. Polar alignment | Manual or automatic three-frame workflow, two bounded same-pier RA steps and spherical axis fit. | Real repeatability and driver-specific movement validation. |
| 15. Focusing | Stored linear HFR/FWHM and star measurements. | Manual focuser movements, autofocus and filter offsets, refocus triggers and recovery. |
| 16. Atlas and GoTo | Offline OpenNGC catalog, custom imports, target visibility with DD/DMS and gpsd/browser location, guarded GoTo within acquisition plans. | Full interactive atlas, additional catalogs and ephemerides, observatory profiles, recommendations, mount operations. |
| 17. Framing | Interactive DSS cutout with draggable camera footprint, angle control and coordinate export. | Durable saved framings and automatic rotator control. |
| 18. Mosaic | Dotted panel overlay, TAN projection, overlap, angle, panel export and scheduled per-panel GoTo, solve and imaging. | Independent panel recipes and multi-night project recovery. |
| 19. Guiding | Optional signed PHD2 and Xvfb package provisioning, service template, event server diagnostics and a pre-slew guider check. | Physical guide compatibility, guiding UI, dither and coordinated ownership. |
| 20. AutoRun | Persisted sequence of exposure groups, concurrent independent jobs, explicit pause/resume/cancel, UTC scheduled starts and exposure progress. | Filter cycling, sequencing across resources, dithering, autofocus, replacements, estimates and recovery of interrupted jobs. |
| 21. Session planner | Immediate and UTC-scheduled pointing plans with persisted queue, plate-solve centering and camera acquisition. | Independent multi-target recipes, twilight rules, dynamic priority and unattended shutdown. |
| 22. Meridian flip | No automated mount flip. | Entire driver-specific flip workflow and side-of-pier verification. |
| 23. Calibration frames | Capture darks, biases, flats and dark flats using exposure groups. | Matched libraries, flat wizard, controllable lights/covers and twilight flats. |
| 24. Image quality | Stored sampled background, noise, HFR, FWHM, eccentricity, measured star count and full saturation rate. | Trend charts, thresholds, transparency baselines and automated quality handling. |
| 25. Live stack | No stacking engine. | Calibration, alignment, stacking, filter-aware export and low-priority execution. |
| 26. Equipment database | Persisted inventory CRUD and initial seed, camera-specific FITS records. | Detailed normalized specification tables, measured sensor curves, general import/export and recommendations. |
| 27–28. Sampling and guidescope | Automatic calculation from stored optical specs and result interpretation. | Full owned-equipment recommendation and performance-driven comparisons. |
| 29. Exposure optimization | Manual electron-rate SNR model and frame-derived read-noise threshold using real bias/read-noise inputs. | Saturation limits model, historical estimates, charts, comparison and transfer into imaging plan. |
| 30. Telescope capabilities | Dawes, Rayleigh, visual limiting magnitude and focal ratio calculated at inventory save. Separate FOV calculator. | Verified manufacturer optics specs and saved dependency combinations. |
| 31. Initial inventory | Optional import including multiple RedCat 71 and ASI294MM Pro inventory entries. | Verified manufacturer specifications and persistent physical serial assignments. |
| 32. Image gallery | JPEG/FITS, metadata, separate target and inventory-backed camera-model filters, pagination and frame-type filter, image quality, basic CSV/JSON acquisition reports. | Bulk export/deletion, comparison, complete search, focus and guiding reports. |
| 33. Observatory safety | Selected weather and safety device readings. Scheduled acquisitions require acknowledgment of absent automatic weather protection. | Safety automation, horizon and Sun avoidance, emergency mount/roof behavior, dew control and unattended protection. |
| 34. Recovery and shutdown | Active jobs are marked failed after restart, schedule persists, paused progress resumes after camera verification. | Bounded hardware recovery policies, ambiguous frame reconciliation and multi-device shutdown. |
| 35. Coordinator | Single process ownership lock, per-camera locks, timed polling, queued shutdown and transactional frame records. | Mount/focuser/rotator/guiding resource arbitration and physical safety preemption. |
| 36. Database | Preserved existing records; versioned migrations for camera jobs, frames, solutions, catalogs, accounts and image quality. | All remaining normalized tables for unimplemented workflows. |
| 37. Security | Argon2, roles, first administrator, password changes, session expiry, same-origin checks, authenticated APIs and WS, NGINX login throttle. | Deployment security review, verified TLS setup and more comprehensive operation-specific controls. |
| 38. Settings and diagnostics | Driver endpoints, appearance, account management, GB storage readings and component readiness checks. | Full settings and support export, service diagnostics in web UI, observatory automation settings. |
| 39. Validation | Automated API/build/math, browsers, official ASCOM simulator and Astrometry.net reference. | ConformU, physical hardware, full deployment on Ubuntu 24.04 and all unavailable workflows. |
| 40. Deliverables | Integrated source, builds, Linux support scripts, data, documentation and current validation evidence. | A complete production release containing every specified workflow. |
