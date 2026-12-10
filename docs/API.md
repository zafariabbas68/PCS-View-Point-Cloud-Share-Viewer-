# HTTP API

Base path `/api`. JSON in/out. If `PCS_API_KEY` is set, send `X-API-Key: <key>` (or `Authorization: Bearer <key>`); `/api/health` is open.
Errors: `{"error": {"code": "...", "message": "..."}}` with status 400/404/413/415/422/500.
Coordinates are absolute (project CRS), in the dataset's units. Every calculation response includes `result_id` (audit trail).

| Method & path | Purpose |
|---|---|
| `GET /health`, `GET /info` | status, version, formats, limits |
| `POST /datasets?filename=a.las&unit=m` | upload: **raw file as request body** (streamed to disk, size-limited). Returns dataset metadata incl. SHA-256 |
| `GET /datasets`, `GET/PATCH/DELETE /datasets/{id}` | list, read, edit `name`/`unit`/`crs`, delete |
| `GET /datasets/{id}/points?max=1000000` | display sample: float32 xyz relative to header `X-Origin` (float64), then optional rgb (u8) and class (u8); headers `X-Count`, `X-Has-Rgb`, `X-Has-Class`, `X-Total` |
| `POST /datasets/{id}/qa` | quality report |
| `POST /datasets/{id}/ground` | `{cell, max_window, slope, initial_dh, max_dh, tolerance, remove_outliers}` -> writes classification |
| `POST /datasets/{id}/volume` | `{surface:{source:all\|ground\|nonground, cell?, max_edge?}, polygon?:[[x,y]..], base:{type:plane\|triangulated\|lowest\|elevation, value?}, cell?}` |
| `POST /datasets/{id}/cutfill` | `{surface, design:{type:elevation,value}\|{type:plane,a,b,c}\|{type:surface,dataset_id,source}, polygon?, cell?}` |
| `POST /datasets/{id}/contours` | `{surface, interval, index_every, smooth}` |
| `POST /datasets/{id}/profile` | `{surface, alignment:[[x,y]..], step, station_start}` |
| `POST /datasets/{id}/sections` | `{surface, alignment, station_start, spacing, step, max_extent, vertical:[[station,z]..], template:{half_width_left,half_width_right,crossfall_left,crossfall_right,cut_slope,fill_slope}, shrink}` |
| `POST /road/{min-radius\|superelevation\|ssd\|curve}` | `{speed_kmh, radius_m, e_max, f, reaction_s, decel_ms2, grade, deflection_deg}` |
| `GET /datasets/{id}/export/{las\|ply\|csv\|landxml}` | `?only=ground`, `?source=ground&cell=` |
| `GET /datasets/{id}/results`, `GET /results/{rid}` | saved results |
| `GET /results/{rid}/report` | self-contained HTML report |
| `GET /results/{rid}/download/{dxf\|geojson\|csv}` | contours (dxf, geojson), sections (csv) |
