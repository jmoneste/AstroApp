# Third-party software and data

- OpenNGC is maintained by Mattia Verga and contributors. The unmodified CSVs, authors file, upstream revision and CC BY-SA 4.0 license are included in `catalogs/OpenNGC/`. [OpenNGC project and data credits](https://github.com/mattiaverga/OpenNGC).
- ASCOM documentation and OpenAPI sources provide the device and management protocol definitions. [ASCOM initiative interface documentation](https://ascom-standards.org/newdocs/), [Alpaca protocol reference](https://ascom-standards.org/AlpacaDeveloper/ASCOMAlpacaAPIReference.html).
- Python dependencies and their precise versions are listed in `server/requirements.lock`. FastAPI, Uvicorn, HTTPX, Pydantic and WebSockets use BSD-family licenses or MIT. Astropy, NumPy, Photutils and SciPy use BSD-family licenses. Dependency distributions supply their individual notices.
- React, React DOM, React Markdown, and Vite use the MIT license. TypeScript uses Apache-2.0. The npm lock records versions and source integrity hashes. Consult installed package notices for transitive dependencies.
- Astrometry.net and Tycho-2 index packages are installed via Ubuntu. Consult the distribution's copyright notices for the [Astrometry.net package](https://packages.ubuntu.com/noble/astrometry.net) and [Tycho-2 index packages](https://packages.ubuntu.com/noble/astrometry-data-tycho2).
- NGINX, systemd, SQLite and optional INDI components are installed from Ubuntu packages. Their license and copyright notices are available under `/usr/share/doc` on the installed host.
- The ASIAIR reference screenshots supplied with the prior project were inspected for workflows. They are not included in the web application or release payload.

- The historical AlpacaPi USB-driver build used a pinned [AlpacaPi](https://github.com/msproul/AlpacaPi) checkout. The archived release used its own build recipe and compatibility patch. The ZWO Linux binary SDKs are fetched from a pinned [ZWOptical.SDK mirror](https://github.com/SharpAstro/ZWOptical.SDK) of the vendor distributions. The Player One camera and wheel SDK archives come from [Player One Astronomy](https://player-one-astronomy.com/service/software/). The current WebApp uses the local INDI package paths documented in [Device support](DEVICE_SUPPORT.md). Vendor SDK terms still apply.

- The offline N.I.N.A. sky cache is obtained separately from the upstream distribution. The downloader should consult the survey and distribution notices on the [official N.I.N.A. download page](https://nighttime-imaging.eu/download/). AstroApp does not bundle or host those sky tiles.
