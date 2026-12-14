# Contributing to AstroApp

Thanks for helping improve an imaging tool built around real side-by-side rigs. Reports from different mounts, filters, skies, networks and touch devices are as welcome as code. If you are new to the project, a focused reproduction or a clearer step in the manual is a good place to start.

## Find your way around

- `frontend/src/` contains the React workspaces and the operator manual used by Help.
- `server/astroapp/` contains FastAPI routes, acquisition coordination, equipment and guide control, scientific processing and storage.
- `server/tests/` covers the backend. `migrations/` tracks SQLite schema changes. `packaging/` and the root shell scripts provision Ubuntu services.
- `catalogs/` holds offline catalog inputs and compatibility data with their own source notices.

Read [TESTING.md](TESTING.md) for a local build. Use test doubles or the available simulator paths to test device behavior. Keep physical tests separate and include the mount firmware, driver version, equipment model and exact permissions or motion you exercised.

## Report a problem

1. Check for an existing issue. Use a short title such as “Guide camera remains busy after cancelling a plan.”
2. Describe the intended result, the observed result and the shortest reproduction. Include AstroApp version or commit, Ubuntu version, CPU architecture, INDI driver and firmware, and browser type for UI problems.
3. Include the acquisition state, camera/rig setup, and whether the result came from real equipment, a simulator or a mocked test. Report multi-camera behavior as a single sequence with the relevant camera slots.
4. If needed, enable traces in **Diagnostics**, reproduce once, then select **Collect logs and stop**. Remove passwords, tokens, identifying device serials, private paths and site coordinates before sharing. Small non-sensitive excerpts are usually enough.

## Submit a change

1. Create a branch from `main`. Keep changes related to the issue so a reviewer can reproduce them.
2. Use the same backend coordinator and device abstractions used by ordinary equipment and acquisition workflows. Preserve saved profiles and existing exposures. Handle unavailable devices explicitly.
3. Run the relevant tests and production build. Add a regression case when the existing suite would miss the failure. Include a desktop and touch check for significant UI changes.
4. Update the in-app manual source at `frontend/src/manual.md` when a control or workflow changes. Update [supported devices](DEVICE_SUPPORT.md) when the driver matrix changes.
5. Open a pull request describing the behavior, relevant tests, and whether real hardware was involved. Call out changes that affect motion, cooldown, storage, credentials, or existing database records.

Please keep captures, the offline N.I.N.A. cache, local settings, diagnostic packages and vendor SDK binaries out of commits. Preserve upstream notices and discuss redistribution before adding third-party datasets or binaries. Credit is recorded in [CONTRIBUTORS.md](CONTRIBUTORS.md).
