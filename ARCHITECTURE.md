# AstroApp architecture

```mermaid
flowchart LR
    Browser["Phone, tablet or laptop"] --> Nginx["NGINX on Ubuntu"]
    Nginx --> API["FastAPI and job coordinator"]
    API --> INDI["Local INDI service"]
    INDI --> Equipment["USB and serial equipment"]
    API --> DB["SQLite job state and profiles"]
    API --> Storage["Local FITS and JPEG previews"]
    API --> Solver["Local Astrometry.net"]
```

## Application boundaries

- **WebApp** · React and TypeScript render device controls, workspaces and status. Authenticated REST requests submit actions. WebSockets report acquisition changes. The selected browser workspace is independent of the capture job's lifetime.
- **Server** · FastAPI loads a single local hardware controller. Acquisition reserves cameras, mount and accessories when required. The native guider uses a separate INDI guide camera and timed guide pulses from the mount. Side by Side jobs coordinate shared actions through server-side barriers.
- **Devices** · A loopback INDI client uses core and vendor-SDK-backed drivers. Mount support uses the configured controller protocol. Capabilities are read from driver properties and available hardware. An unavailable or unsupported property surfaces as such in the API.
- **Persistence** · SQLite holds profile, queue and exposure metadata. Scientific FITS and display JPEGs live on disk with separate roles. The solver, focus analyzer and scientific image measurements run on the mini PC.
- **Deployment** · The installer configures NGINX and systemd under an unprivileged service account. It preserves user data across updates. The offline N.I.N.A. survey cache is read locally when the user supplies it.

## Where to start in the code

- `frontend/src/main.tsx` and `navigation.tsx` route workspaces. `frontend/src/manual.md` is the Help source.
- `server/astroapp/acquisition.py`, `guiding.py`, `mount_workflows.py` and `meridian.py` coordinate work.
- `server/astroapp/local_indi.py` and `indi_stream.py` handle the local transport and device semantics.
- `server/astroapp/images.py`, `astronomy.py` and `calculations.py` process images, solves and observing information.
- `migrations/` defines the database schema. The root scripts and `packaging/` configure Ubuntu services.

The earlier Android/Alpaca source is retained in `app/` and is independent of the current local INDI WebApp. [Current setup](INSTALLATION.md)
