> Historical planning notes. See [README](README.md) and the [current checklist](IMPLEMENTATION_CHECKLIST.md) for the web implementation.

# Debian migration status

This is unfinished development work, not a production release. The project began as an Android application; the original source remains in `app/` and the directory was not a Git repository when inspected.

## Implemented and checked

- FastAPI service with a CLI-created Argon2 administrator, session cookies, same-origin checks on mutating browser requests, and SQLite schema initialization.
- Authenticated equipment records with add, edit, delete and explicit one-time import of the supplied inventory names; specifications are not invented.
- Authenticated Alpaca IPv4 discovery, manual server profiles, management enumeration and read-only telemetry for ten types. These are direct Alpaca calls and do not send movement commands.
- Telescope, sampling, guide scale, field-of-view and simplified input-based exposure/SNR calculators; formula-level tests. The exposure calculator does not analyze FITS images or recommend settings.
- Independent atomic no-overwrite FITS writing and JPEG preview routines with numerical tests; not connected to cameras or exposed as an acquisition feature.
- React/TypeScript frontend with responsive navigation for the implemented features. The build runs; a basic local browser sign-in and overview were checked.

## Not implemented

Hardware connections and commands, INDI client and vendor SDK integrations, PHD2, device ownership coordination, safety monitoring, persistent acquisition jobs, image gallery, full image metadata, plate solving, centering, autofocus, catalogs and target visibility, advanced exposure and equipment recommendation modules, recovery, complete account management, production deployment, TLS configuration, installer/update/uninstall/backup/restore, service definitions, and release archive are absent. Inventory properties are not yet editable in the frontend. The current server's security is not production-reviewed.

## Environment and validation

Development host: Ubuntu-derived AnduinOS, Python 3.13, Node 20, x86-64; not Debian 12 or 13. Local `npm run build`, Python syntax compilation, dependency consistency check, and Python tests ran successfully. Tests use generated fixtures and mocks and do not move hardware. Astrometry.net, NGINX, Debian package installation, systemd service startup, browser-disconnection jobs, Android-to-web migration and physical hardware have not been validated. See `VALIDATION_REPORT.md` for the current commands.
