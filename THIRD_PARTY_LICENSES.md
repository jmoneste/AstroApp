# Third-party software and data

- OpenNGC is maintained by Mattia Verga and contributors. The unmodified CSVs, authors file, upstream revision and CC BY-SA 4.0 license are included in `catalogs/OpenNGC/`. [OpenNGC project and data credits](https://github.com/mattiaverga/OpenNGC).
- The Sharpless Sh2 catalog is derived from the public NASA HEASARC Sharpless H II Regions table (Sharpless 1959). The 313 J2000 coordinate and diameter records and their source details are in `catalogs/Sharpless/`. [HEASARC catalog documentation](https://heasarc.gsfc.nasa.gov/W3Browse/all/hiiregion.html).
- Python dependencies and their precise versions are listed in `server/requirements.lock`. FastAPI, Uvicorn, HTTPX, Pydantic and WebSockets use BSD-family licenses or MIT. Astropy, NumPy, Photutils and SciPy use BSD-family licenses. Dependency distributions supply their individual notices.
- React, React DOM, React Markdown, and Vite use the MIT license. TypeScript uses Apache-2.0. The npm lock records versions and source integrity hashes. Consult installed package notices for transitive dependencies.
- Astrometry.net and Tycho-2 index packages are installed via Ubuntu. Consult the distribution's copyright notices for the [Astrometry.net package](https://packages.ubuntu.com/noble/astrometry.net) and [Tycho-2 index packages](https://packages.ubuntu.com/noble/astrometry-data-tycho2).
- NGINX, systemd, SQLite and optional INDI components are installed from Ubuntu packages. Their license and copyright notices are available under `/usr/share/doc` on the installed host.
- The ASIAIR reference screenshots supplied with the prior project were inspected for workflows. They are not included in the web application or release payload.


- The offline N.I.N.A. sky cache is obtained separately from the upstream distribution. The downloader should consult the survey and distribution notices on the [official N.I.N.A. download page](https://nighttime-imaging.eu/download/). AstroApp does not bundle or host those sky tiles.
