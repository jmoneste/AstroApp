> Historical planning notes. See [README](README.md) and the [current checklist](IMPLEMENTATION_CHECKLIST.md) for the web implementation.

# Planned Linux mini-PC image storage

This document describes future work; the app does not yet save captures on the mini PC. Use the official Alpyca camera client on the mini PC to retrieve the standard Alpaca `ImageArray` (or `ImageArrayRaw` and metadata) after `ImageReady`. Alpyca is a client library that works against Alpaca over the network; it is not a standard remote file-browsing or server-side save endpoint. Its documentation demonstrates combining the data with NumPy and Astropy to save FITS. The library is not intrinsically Linux-only; Linux is the intended deployment for this project.

A separately installed, optional local archival service would coordinate acquisition identity and ownership, read the completed image once via Alpaca, save an unmodified full-resolution FITS file with verified metadata in a user-configured directory, then generate a separate reduced preview for Android. Standard device commands would continue directly over Alpaca, not through a proxy. The app would need explicit setup of the service URL, authenticated/trusted access, status and errors, and camera ownership so it does not race another client or overwrite the last frame before archival completes.

Before implementation, define service API and per-camera exposure IDs, filename policy, directory permissions, collision-safe atomic writes, free-space behavior, metadata provenance, FITS axis orientation and bit-depth handling, reconnection and crash recovery, duplicate prevention, multi-camera concurrency, thumbnails, and a way to test archive integrity against the official simulators. No public Internet exposure or cloud dependency is needed. Never claim a frame was stored until the service verifies the completed write.

Reference: https://ascom-standards.org/alpyca/alpaca.camera.html
