# Validation status

Last full run: **65 automated tests + 18 browser checks, all passing** (Python 3.13, NumPy 2.5, SciPy 1.18, Starlette 1.7).

## 1. What is verified, and against what

All checks below compare against an **analytic or hand-derived answer**, not against another program's output.

| Area | Check | Result |
|---|---|---|
| LAS I/O | Write/read round trip at UTM-size coordinates (500 000, 4 500 000) | max error 0.5 mm (= the 1 mm scale quantisation); header bytes checked against the spec; truncated and garbage files handled |
| Plane volume | Surface vs level, jittered grid, mixed cut/fill triangles | exact to 1e-9 relative |
| Sloped datum, UTM offsets | Volume against a tilted plane; coordinates at 4.5e6 | exact to 1e-9 |
| Cone stockpile (analytic pi r^2 h / 3) | TIN, fixed base | within 1 % |
| Cone with boundary, flat and tilted ground | Plane and triangulated base, polygon grid method | within 1.5 %; cell-halving change < 1 % |
| Stockpile, 5 M-point flat-ground scene | Plane base | error +0.07 %; triangulated -0.22 % |
| Cut/fill between surfaces (linear difference) | Grid method | exact to 1e-4 |
| Contours | Plane: straight lines at the exact x; noisy terrain: **every contour vertex re-interpolated on the TIN equals its level** (1e-5); cone: closed rings, radius within 1 % | pass |
| Ground filter, synthetic site (slope + 3 buildings + 60 trees) | precision / recall | 99.8 % / 100 %; DTM 99 % within 7 cm, RMSE 2.8 cm |
| Section areas | Flat ground, fill and cut sections closed-form (12.0 and 11.5 m^2); sloping ground; **side-hill with daylighting, hand derivation 1.5625 m^2** | within 0.2 % |
| Road formulas | R_min 80 km/h (251.97 m), superelevation, SSD (128.3 m), curve T/L/C/E/M | match hand calculation |
| API / UI | Live server over HTTP and the real UI in Chromium: upload, classify, click-pick a boundary in 3D, compute volume (523.5 vs analytic 523.6 m^3), contours, sections, exports, auth, size limit | pass |

Performance (5 M points, 100 MB LAS, this container): ingest < 1 s, quality report 3 s, ground filter 0.7 s, 1.5 M-point TIN 12 s,
volume 5 s, contours 3 s. Peak memory about 1.4 GB. **Use a host with at least 2 GB RAM for large clouds.**

## 2. Bugs the tests found during this rewrite

* Left-side catch point was searched inward (design sections failed on every station).
* Ground filter let a smooth conical mound survive by lowering it in many sub-threshold steps; fixed by comparing with the original minima. A regression test covers it.
* QA density was biased low-spacing by tiny occupancy cells; plane-fit RMS hid bad boundaries by measuring only inliers.

## 3. Known limits you must understand (and tell clients)

1. **Ground under a pile cannot be seen.** Any boundary-based base (plane/triangulated) is an estimate. On flat ground the error is ~0.1 %; on a
   synthetic site with 4 m of terrain curvature across a 90 m footprint it was **+9 %**. The tool reports the ring's RMS about the plane, warns when it exceeds 0.15,
   and gives a `volume_uncertainty_estimate`. A ring that is level but a bowl underneath is undetectable. For contractual volumes use a pre-construction base survey and cut/fill between surfaces.
2. **Ground classification can be scored against a file's own classes.** When a file arrives with classes, the first 'Classify ground' keeps them as a reference and reports agreement, precision, recall, where false ground falls by class, and a disagreement map (unclassified points are not scored). Verified on synthetic scenes only; Autzen figures are to be recorded from a real run.
3. **The ground filter is height-based.** Objects wider than *max object width* or lower than *min object height* are not separated; a low smooth mound looks like terrain.
   The result is automatic classification: review it. It does not classify buildings or vegetation (the old version only pretended to).
3. **Grid-based volumes** (inside a boundary, or surface vs surface) have a discretisation error; the cell-halving change is reported.
4. **Earthwork sections** use average end area and straight grades between PVIs (no vertical curves, no centroid correction on tight curves). Side slopes are found per side with the first intersection.
5. **No reprojection.** The CRS field is metadata; EPSG is read from LAS headers when present. Make sure the file is in a projected coordinate system (the QA tool warns about degrees).
6. Road tables: the side-friction table is indicative (AASHTO metric); verify against your national standard. Formulas are exposed with their inputs.
7. Display: the 3D view shows a thinned sample (up to 1.2 M points); **calculations always use every point.**

## 4. Not verified yet - do this before a commercial launch

* **No real-world dataset has been tested.** Everything above is synthetic. Run `scripts/validate_volume.py` on scans where you have a trusted reference
  (total-station / GNSS surveyed volume, or the result from Trimble Business Center, Pix4D, Civil 3D, etc.) and record the differences. Aim for a spread of terrain, density and sensors.
* LAZ input (needs `laspy`), E57 (unsupported), LAS with extra-byte or waveform records beyond header-declared record length, huge files (> 50 M points).
* DXF opens structurally correct (R12 ASCII, 3D polylines) but was **not opened in AutoCAD/QGIS**; LandXML is schema-shaped and well-formed but was **not imported into** Civil 3D/TBC.
* Docker image and the Electron wrapper were not built or run in this environment.
* No user accounts / multi-tenant isolation: the API key is a single shared secret. Add a real auth layer before exposing it to several customers.
* Browser support tested on headless Chromium only; touch gestures are not implemented.

## 5. Suggested acceptance protocol with a client

1. Pick 3-5 of their past jobs with a trusted reference volume. 2. Run the QA tool and record warnings. 3. Compute with the base method they used.
4. Record difference % and the tool's uncertainty estimate per job. 5. Agree the tolerance in writing (typically 1-3 % for stockpiles). 6. Keep the generated reports (they contain the file SHA-256, parameters and software version).
