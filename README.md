# PCS-View

Point cloud survey analysis in the browser: load a LAS / LAZ / PLY / XYZ scan, check its quality, classify ground,
and compute **stockpile volumes, cut/fill, contours, profiles and road earthworks** with an audit-trail report for every result.

* Engine: Python (NumPy, SciPy), exact TIN integration, no black boxes. Every calculation is covered by a test with a known analytic answer.
* API: Starlette + Uvicorn. UI: dependency-free WebGL viewer (works offline; no CDN).
* Coordinates stay in float64 end to end (survey coordinates like 4 500 000 m are never squeezed into float32).

> **Read [docs/VALIDATION.md](docs/VALIDATION.md) before presenting results to a client.** It states exactly what has been verified,
> what has not (notably: no real-world dataset has been checked yet), and how to validate against your own reference volumes.

## Quick start

```bash
pip install -r requirements.txt
python run.py                      # http://127.0.0.1:8000
```

Docker: `docker build -t pcs-view . && docker run -p 8000:8000 -v pcsdata:/data -e PCS_API_KEY=change-me pcs-view`

Settings (environment): `PCS_DATA_DIR` (default `./data`), `PCS_API_KEY` (if set, every `/api` call needs header `X-API-Key`),
`PCS_MAX_UPLOAD_MB` (2048), `PCS_MAX_POINTS` (20 000 000; larger files are stride-decimated and flagged), `PCS_CORS_ORIGINS`, `HOST`, `PORT`.

## What it does

| Tool | Method |
|---|---|
| Quality check | Density, nominal spacing, voids, duplicates, k-NN statistical outliers, unit sanity (flags lat/long degrees) |
| Ground classification | Progressive morphological filter (Zhang et al. 2003), parameters exposed; ASPRS class 2 written to the dataset |
| Stockpile volume | Exact TIN integration (no polygon) or grid integration inside a boundary; base = fixed level, plane fitted to the boundary ring (robust), triangulated ring, or lowest point. Reports cell-halving convergence, boundary coverage and a **volume uncertainty estimate**; warns when the base is not credible |
| Cut / fill | Exact against a level or tilted plane; grid method against another surface; cut, fill, net, overlap coverage, plan heat-map |
| Contours | Exact marching-triangles on the TIN, index contours, optional smoothing, DXF and GeoJSON export |
| Profile / sections | Alignment with stationing, TIN profile, design sections (vertical grades + template + cut/fill daylight slopes), average-end-area volumes, mass-haul ordinates with fill factor, CSV |
| Road calculator | Minimum radius, superelevation, stopping sight distance, horizontal curve elements (metric) |
| Export | LAS 1.2, PLY, CSV, LandXML TIN, DXF/GeoJSON contours, HTML calculation reports |

Sign convention everywhere: **cut** = existing above design (remove), **fill** = existing below design (add), **net = cut - fill** (positive = surplus).

## Supported input

LAS 1.0-1.4 (formats 0-10, scale/offset applied in float64, CRS read from the header when present), PLY (ASCII, binary LE/BE),
XYZ / CSV / TXT / PTS / ASC (header names recognised). **LAZ** works if you `pip install "laspy[lazrs]"` (not exercised by the test-suite).

**Not supported, and refused with an explanation:** Trimble RealWorks (`.rwcx/.rwi/.rwp`), E57, FARO, ReCap. These are proprietary binary formats;
the previous version "parsed" them by guessing float offsets, which produces plausible-looking garbage. Export LAS/LAZ from the originating software instead.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                              # 65 tests: IO, exact volumes, contours, ground filter, sections, roads, live HTTP API
python tests/e2e_browser.py shots/  # drives the real UI in headless Chromium (needs `playwright install chromium`)
python scripts/validate_volume.py pile.las --polygon boundary.csv --reference 1534.2 --tolerance-pct 2
```

## Layout

```
pcsview/   cloud.py io/ surface.py volume.py contours.py sections.py roads.py filters.py exports.py report.py store.py api.py
frontend/  index.html style.css viewer.js (WebGL) app.js
tests/     unit + API tests, synthetic scenes with known truth, browser e2e
electron/  desktop wrapper, carried over unchanged from v2 (starts run.py); not tested in this rewrite
docs/      VALIDATION.md, API.md
```

## What changed from v2 (and why)

The v2 code had results that looked real but were not: ground = "lowest point + 2 m", "building/vegetation" = height percentiles,
cut/fill matched points by array index and multiplied by 0.01, "orthophoto" was a grey height-map, the Trimble reader guessed byte offsets,
volume used the lowest point as base with no warning, exports were capped at 5 000 points, `main.py` used `os` without importing it,
and the contour code called a removed matplotlib API. All of that was replaced, not patched. Features that could not be done honestly were dropped
(RealWorks parsing, true orthophotos, semantic building/vegetation classes) and are listed under *Not yet* in VALIDATION.md.
