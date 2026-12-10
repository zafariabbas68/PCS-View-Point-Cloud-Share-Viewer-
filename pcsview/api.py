"""HTTP API (Starlette). All heavy work runs in a thread pool."""
from __future__ import annotations

import hmac
import json
import logging
import math
import os
import re
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal, Optional

import numpy as np
from pydantic import BaseModel, Field, ValidationError
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__, contours as contour_mod, exports, filters, roads, sections, volume
from .cloud import thin_to_target
from .config import Settings, get_settings
from .errors import NotFound, PcsError
from .io import SUPPORTED, load_any
from .io.las import write_las
from .io.ply import write_ply
from .report import render_report
from .store import Store, check_id, sha256_file
from .surface import TIN, auto_cell, grid_reduce

log = logging.getLogger("pcsview")
FRONTEND = Path(__file__).resolve().parent.parent / "frontend"


def jsonable(o: Any):
    if isinstance(o, dict):
        return {str(k): jsonable(v) for k, v in o.items() if k != "tin"}
    if isinstance(o, (list, tuple)):
        return [jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return jsonable(o.tolist())
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (float, np.floating)):
        return float(o) if math.isfinite(o) else None
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def J(data, status=200, headers=None):
    return JSONResponse(jsonable(data), status_code=status, headers=headers)


# ---- request models -------------------------------------------------------------
class SurfaceSpec(BaseModel):
    source: Literal["all", "ground", "nonground"] = "all"
    cell: Optional[float] = Field(None, gt=0)
    max_edge: Optional[float] = Field(None, gt=0)


Pt2 = list[float]


def _pts2(v, name, minimum=2, maximum=20000):
    if v is None:
        return None
    if not (minimum <= len(v) <= maximum) or any(len(p) != 2 or not all(math.isfinite(c) for c in p) for p in v):
        raise PcsError(f"{name} must be a list of {minimum}-{maximum} finite [x, y] pairs")
    return v


class GroundReq(BaseModel):
    cell: float = Field(1.0, gt=0)
    max_window: float = Field(33.0, gt=0)
    slope: float = Field(0.3, gt=0, le=2)
    initial_dh: float = Field(0.2, gt=0)
    max_dh: float = Field(2.5, gt=0)
    tolerance: float = Field(0.3, gt=0)
    remove_outliers: bool = False


class VolumeReq(BaseModel):
    surface: SurfaceSpec = SurfaceSpec()
    polygon: Optional[list[Pt2]] = None
    base: Optional[dict] = None
    cell: Optional[float] = Field(None, gt=0)


class CutFillReq(BaseModel):
    surface: SurfaceSpec = SurfaceSpec()
    design: dict
    polygon: Optional[list[Pt2]] = None
    cell: Optional[float] = Field(None, gt=0)


class ContourReq(BaseModel):
    surface: SurfaceSpec = SurfaceSpec(source="all")
    interval: float = Field(1.0, gt=0)
    index_every: int = Field(5, ge=0, le=100)
    smooth: int = Field(0, ge=0, le=4)


class ProfileReq(BaseModel):
    surface: SurfaceSpec = SurfaceSpec()
    alignment: list[Pt2]
    step: float = Field(1.0, gt=0)
    station_start: float = 0.0


class SectionsReq(BaseModel):
    surface: SurfaceSpec = SurfaceSpec()
    alignment: list[Pt2]
    station_start: float = 0.0
    spacing: float = Field(10.0, gt=0)
    step: float = Field(0.25, gt=0)
    max_extent: float = Field(60.0, gt=0, le=500)
    vertical: list[Pt2]
    template: dict = {}
    shrink: float = Field(1.0, gt=0, lt=3)


class SpeedRadius(BaseModel):
    speed_kmh: float
    radius_m: Optional[float] = None
    e_max: float = 0.06
    f: Optional[float] = None
    reaction_s: float = 2.5
    decel_ms2: float = 3.4
    grade: float = 0.0
    deflection_deg: Optional[float] = None


class PatchReq(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    unit: Optional[Literal["m", "ft", "us-ft"]] = None
    crs: Optional[str] = Field(None, max_length=200)


async def body(request: Request, model):
    try:
        raw = await request.json()
    except Exception:  # noqa: BLE001
        raise PcsError("Request body must be valid JSON")
    try:
        return model.model_validate(raw)
    except ValidationError as e:
        msg = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
        raise PcsError(f"Invalid request: {msg}", "validation_error", 422)


# ---- application -----------------------------------------------------------------
def create_app(settings: Settings | None = None) -> Starlette:
    st = settings or get_settings()
    store = Store(st.data_dir)
    cache_lock = threading.Lock()
    tin_cache: "OrderedDict[tuple, TIN]" = OrderedDict()
    lod_cache: "OrderedDict[tuple, bytes]" = OrderedDict()

    # -- helpers
    def get_tin(ds_id: str, spec: SurfaceSpec) -> TIN:
        meta = store.meta(ds_id)
        key = (ds_id, meta.get("revision", 0), spec.source, spec.cell, spec.max_edge)
        with cache_lock:
            if key in tin_cache:
                tin_cache.move_to_end(key)
                return tin_cache[key]
        cloud = store.load(ds_id)
        xyz = cloud.xyz
        if spec.source != "all":
            if cloud.classification is None or not (cloud.classification == 2).any():
                raise PcsError("This dataset has no ground classification yet. Run 'Classify ground' first.", "needs_ground")
            sel = cloud.classification == 2
            xyz = xyz[sel] if spec.source == "ground" else xyz[~sel]
            if len(xyz) < 3:
                raise PcsError(f"Too few '{spec.source}' points to build a surface")
        cell = spec.cell or auto_cell(xyz, st.max_tin_points)
        if len(xyz) > st.max_tin_points or spec.cell:
            xyz = grid_reduce(xyz, cell, "mean")
        tin = TIN.build(xyz, max_edge=spec.max_edge)
        tin.stats["surface_cell"] = float(cell)
        tin.stats["source_points"] = int(len(xyz))
        with cache_lock:
            tin_cache[key] = tin
            while len(tin_cache) > 4:
                tin_cache.popitem(last=False)
        return tin

    def surface_info(tin: TIN, spec: SurfaceSpec) -> dict:
        return {"source": spec.source, **tin.stats, "plan_area": tin.area_2d()}

    def record(ds_id, kind, params, result):
        rid = store.save_result(ds_id, kind, params, jsonable(result))
        result["result_id"] = rid
        return result

    def resolve_design(design: dict) -> dict:
        d = dict(design)
        if d.get("type") == "surface":
            ds = check_id(str(d.get("dataset_id", "")))
            spec = SurfaceSpec(source=d.get("source", "all"), cell=d.get("cell"))
            d["tin"] = get_tin(ds, spec)
        return d

    # -- handlers
    async def health(request):
        return J({"status": "ok", "version": __version__})

    async def info(request):
        return J({"version": __version__, "formats": SUPPORTED, "max_upload_mb": st.max_upload_mb,
                  "max_points": st.max_points, "auth_required": bool(st.api_key)})

    async def upload(request: Request):
        filename = os.path.basename(request.query_params.get("filename", "upload.bin")) or "upload.bin"
        filename = re.sub(r"[^\w.\- ()]", "_", filename)[:200]
        ext = Path(filename).suffix.lower()
        unit = request.query_params.get("unit", "m")
        limit = st.max_upload_mb * 1024 * 1024
        clen = request.headers.get("content-length")
        if clen and clen.isdigit() and int(clen) > limit:
            raise PcsError(f"File exceeds the {st.max_upload_mb} MB upload limit", "too_large", 413)
        fd, tmp = tempfile.mkstemp(suffix=ext, dir=store.tmp_dir)
        total = 0
        try:
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    total += len(chunk)
                    if total > limit:
                        raise PcsError(f"File exceeds the {st.max_upload_mb} MB upload limit", "too_large", 413)
                    f.write(chunk)
            if total == 0:
                raise PcsError("Empty upload")

            def ingest():
                sha = sha256_file(Path(tmp))
                cloud, inf = load_any(tmp, ext, st.max_points)
                name = Path(filename).stem
                return store.create(cloud, name, filename, sha, inf, unit)
            meta = await run_in_threadpool(ingest)
        finally:
            Path(tmp).unlink(missing_ok=True)
        return J(meta, 201)

    async def list_ds(request):
        return J({"datasets": store.list()})

    async def get_ds(request):
        return J(store.meta(request.path_params["id"]))

    async def patch_ds(request):
        i = request.path_params["id"]
        req = await body(request, PatchReq)
        ch = {k: v for k, v in req.model_dump().items() if v is not None}
        return J(store.update_meta(i, **ch))

    async def delete_ds(request):
        i = request.path_params["id"]
        store.delete(i)
        with cache_lock:
            for k in [k for k in tin_cache if k[0] == i]:
                tin_cache.pop(k)
            for k in [k for k in lod_cache if k[0] == i]:
                lod_cache.pop(k)
        return Response(status_code=204)

    async def points(request: Request):
        i = request.path_params["id"]
        meta = store.meta(i)
        try:
            maxn = int(request.query_params.get("max", 1_000_000))
        except ValueError:
            raise PcsError("max must be an integer")
        maxn = min(max(maxn, 1000), 5_000_000)
        key = (i, meta.get("revision", 0), maxn)

        def build():
            cloud = store.load(i)
            idx = thin_to_target(cloud.xyz, maxn)
            mn = np.floor(cloud.xyz.min(axis=0))
            rel = (cloud.xyz[idx] - mn).astype(np.float32)
            parts = [rel.tobytes()]
            has_rgb = cloud.rgb is not None
            has_cls = cloud.classification is not None
            if has_rgb:
                parts.append(np.ascontiguousarray(cloud.rgb[idx]).tobytes())
            if has_cls:
                parts.append(cloud.classification[idx].tobytes())
            hdr = {"X-Origin": ",".join(repr(float(v)) for v in mn), "X-Count": str(len(idx)),
                   "X-Has-Rgb": "1" if has_rgb else "0", "X-Has-Class": "1" if has_cls else "0",
                   "X-Total": str(len(cloud)), "Access-Control-Expose-Headers": "X-Origin,X-Count,X-Has-Rgb,X-Has-Class,X-Total"}
            return b"".join(parts), hdr

        with cache_lock:
            hit = lod_cache.get(key)
        if hit is None:
            hit = await run_in_threadpool(build)
            with cache_lock:
                lod_cache[key] = hit
                while len(lod_cache) > 3:
                    lod_cache.popitem(last=False)
        data, hdr = hit
        return Response(data, media_type="application/octet-stream", headers=hdr)

    async def qa(request):
        i = request.path_params["id"]
        meta = store.meta(i)

        def run():
            cloud = store.load(i)
            rep = filters.quality_report(cloud.xyz, meta.get("unit", "m"))
            if cloud.classification is not None:
                u, c = np.unique(cloud.classification, return_counts=True)
                rep["classification_counts"] = {filters.ASPRS.get(int(a), f"class {int(a)}"): int(b) for a, b in zip(u, c)}
            rep["source_warnings"] = meta.get("warnings", [])
            return rep
        res = await run_in_threadpool(run)
        return J(record(i, "qa", {}, res))

    async def ground(request):
        i = request.path_params["id"]
        req = await body(request, GroundReq)

        def run():
            cloud = store.load(i)
            xyz = cloud.xyz
            keep = np.ones(len(xyz), bool)
            removed = 0
            if req.remove_outliers:
                out = filters.statistical_outliers(xyz)
                keep = ~out
                removed = int(out.sum())
            g = np.zeros(len(xyz), bool)
            g[keep] = filters.classify_ground(xyz[keep], req.cell, req.max_window, req.slope, req.initial_dh, req.max_dh, req.tolerance)
            cls = np.where(g, 2, 1).astype(np.uint8)
            cls[~keep] = 7
            meta = store.set_classification(i, cls)
            ref = store.reference_classification(i)
            comparison = filters.compare_ground(ref, g, xyz[:, :2]) if ref is not None and len(ref) == len(g) else None
            with cache_lock:
                for k in [k for k in lod_cache if k[0] == i]:
                    lod_cache.pop(k)
            res = {"method": "Progressive morphological filter (Zhang et al. 2003)", "points": int(len(xyz)),
                   "ground": int(g.sum()), "non_ground": int((~g & keep).sum()), "noise_removed": removed,
                   "ground_pct": float(g.mean() * 100), "revision": meta["revision"], "comparison": comparison,
                   "warnings": ["Automatic classification. Objects wider than max_window (" + f"{req.max_window:g}" + " units) can be kept as ground; review the result before relying on it."]}
            return res
        res = await run_in_threadpool(run)
        return J(record(i, "ground", req.model_dump(), res))

    async def volume_(request):
        i = request.path_params["id"]
        req = await body(request, VolumeReq)
        _pts2(req.polygon, "polygon", 3)

        def run():
            tin = get_tin(i, req.surface)
            res = volume.stockpile_volume(tin, req.polygon, req.base, req.cell, st.max_grid_cells)
            res["surface"] = surface_info(tin, req.surface)
            return res
        res = await run_in_threadpool(run)
        return J(record(i, "volume", req.model_dump(), res))

    async def cutfill(request):
        i = request.path_params["id"]
        req = await body(request, CutFillReq)
        _pts2(req.polygon, "polygon", 3)

        def run():
            tin = get_tin(i, req.surface)
            res = volume.cut_fill(tin, resolve_design(req.design), req.polygon, req.cell, st.max_grid_cells)
            res["surface"] = surface_info(tin, req.surface)
            return res
        res = await run_in_threadpool(run)
        p = req.model_dump()
        return J(record(i, "cutfill", p, res))

    async def contours_(request):
        i = request.path_params["id"]
        req = await body(request, ContourReq)

        def run():
            tin = get_tin(i, req.surface)
            lines = contour_mod.contours(tin, req.interval, req.index_every, req.smooth)
            length = sum(float(np.hypot(*np.diff(np.array(c["points"]), axis=0).T).sum()) for c in lines)
            return {"method": "exact marching-triangles contours on the TIN", "count": len(lines), "total_length": length,
                    "interval": req.interval, "lines": lines, "surface": surface_info(tin, req.surface), "warnings": []}
        res = await run_in_threadpool(run)
        return J(record(i, "contours", req.model_dump(), res))

    async def profile_(request):
        i = request.path_params["id"]
        req = await body(request, ProfileReq)
        _pts2(req.alignment, "alignment", 2)

        def run():
            tin = get_tin(i, req.surface)
            al = sections.Alignment(req.alignment, req.station_start)
            p = sections.profile(tin, al, req.step)
            p["method"] = "TIN interpolation along the alignment"
            p["warnings"] = [] if p["coverage_pct"] > 99.9 else [f"{100 - p['coverage_pct']:.1f}% of stations fall outside the surface"]
            return p
        res = await run_in_threadpool(run)
        return J(record(i, "profile", req.model_dump(), res))

    async def sections_(request):
        i = request.path_params["id"]
        req = await body(request, SectionsReq)
        _pts2(req.alignment, "alignment", 2)
        _pts2(req.vertical, "vertical", 2, 1000)

        def run():
            tin = get_tin(i, req.surface)
            al = sections.Alignment(req.alignment, req.station_start)
            if al.length / req.spacing > 5000:
                raise PcsError("Too many stations; increase the spacing")
            r = sections.design_sections(tin, al, req.spacing, req.vertical, req.template, req.step, req.max_extent, req.shrink)
            r["surface"] = surface_info(tin, req.surface)
            return r
        res = await run_in_threadpool(run)
        return J(record(i, "sections", req.model_dump(), res))

    async def road(request):
        kind = request.path_params["kind"]
        req = await body(request, SpeedRadius)
        if kind == "min-radius":
            r = roads.minimum_radius(req.speed_kmh, req.e_max, req.f)
        elif kind == "superelevation":
            if req.radius_m is None:
                raise PcsError("radius_m is required")
            r = roads.required_superelevation(req.speed_kmh, req.radius_m, req.f)
        elif kind == "ssd":
            r = roads.stopping_sight_distance(req.speed_kmh, req.reaction_s, req.decel_ms2, req.grade)
        elif kind == "curve":
            if req.radius_m is None or req.deflection_deg is None:
                raise PcsError("radius_m and deflection_deg are required")
            r = roads.horizontal_curve(req.radius_m, req.deflection_deg)
        else:
            raise NotFound("Unknown calculation")
        return J(r)

    async def export_ds(request: Request):
        i = request.path_params["id"]
        fmt = request.path_params["fmt"].lower()
        meta = store.meta(i)
        if fmt not in ("las", "ply", "csv", "landxml"):
            raise PcsError("Format must be las, ply, csv or landxml")
        suffix = {"las": ".las", "ply": ".ply", "csv": ".csv", "landxml": ".xml"}[fmt]
        fd, tmp = tempfile.mkstemp(suffix=suffix, dir=store.tmp_dir)
        os.close(fd)

        def run():
            if fmt == "landxml":
                src = request.query_params.get("source", "all")
                if src not in ("all", "ground", "nonground"):
                    raise PcsError("source must be all, ground or nonground")
                spec = SurfaceSpec(source=src, cell=float(request.query_params["cell"]) if "cell" in request.query_params else None)
                tin = get_tin(i, spec)
                Path(tmp).write_text(exports.landxml_surface(tin, meta["name"], meta.get("unit", "m")), encoding="utf-8")
                return
            cloud = store.load(i)
            if request.query_params.get("only") == "ground" and cloud.classification is not None:
                cloud = cloud.subset(cloud.classification == 2)
            {"las": write_las, "ply": write_ply, "csv": exports.write_csv}[fmt](tmp, cloud)
        try:
            await run_in_threadpool(run)
        except Exception:
            Path(tmp).unlink(missing_ok=True)
            raise
        safe = re.sub(r"[^\w.\-]", "_", meta["name"]) + suffix
        return FileResponse(tmp, filename=safe, background=BackgroundTask(lambda: Path(tmp).unlink(missing_ok=True)))

    async def results_list(request):
        return J({"results": store.results_for(request.path_params["id"])})

    async def result_get(request):
        return J(store.result(request.path_params["rid"]))

    async def result_report(request):
        rec = store.result(request.path_params["rid"])
        meta = store.meta(rec["dataset_id"])
        titles = {"volume": "Volume calculation", "cutfill": "Cut and fill analysis", "contours": "Contour generation",
                  "sections": "Alignment cut/fill and earthworks", "profile": "Longitudinal profile", "qa": "Data quality assessment",
                  "ground": "Ground classification"}
        res = rec["result"]
        res = {k: v for k, v in res.items() if k not in ("lines", "preview", "sections", "z_histogram", "x", "y", "z", "station", "result_id")}
        title = f"{titles.get(rec['kind'], rec['kind'])} - {meta['name']}"
        html = render_report(title, meta, rec["kind"], rec["params"], res, rec["created"])
        return HTMLResponse(html, headers={"Content-Disposition": f'inline; filename="report-{rec["kind"]}.html"'})

    async def result_download(request):
        rec = store.result(request.path_params["rid"])
        fmt = request.path_params["fmt"]
        res = rec["result"]
        if rec["kind"] == "contours" and fmt == "dxf":
            return Response(exports.contours_dxf(res["lines"]), media_type="application/dxf",
                            headers={"Content-Disposition": 'attachment; filename="contours.dxf"'})
        if rec["kind"] == "contours" and fmt == "geojson":
            meta = store.meta(rec["dataset_id"])
            epsg = int(meta["crs"].split(":")[1]) if (meta.get("crs") or "").startswith("EPSG:") else None
            return J(contour_mod.to_geojson(res["lines"], epsg), headers={"Content-Disposition": 'attachment; filename="contours.geojson"'})
        if rec["kind"] == "sections" and fmt == "csv":
            return Response(exports.sections_csv(res["sections"]), media_type="text/csv",
                            headers={"Content-Disposition": 'attachment; filename="sections.csv"'})
        raise PcsError("This result cannot be downloaded in that format")

    # -- error handling
    async def pcs_error(request, exc: PcsError):
        return J({"error": {"code": exc.code, "message": exc.message}}, exc.status)

    async def other_error(request, exc: Exception):
        log.exception("Unhandled error")
        return J({"error": {"code": "internal", "message": "Unexpected server error"}}, 500)

    class Auth:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http" and st.api_key and scope["path"].startswith("/api/") and scope["path"] != "/api/health" and scope["method"] != "OPTIONS":
                h = dict(scope["headers"])
                supplied = h.get(b"x-api-key", b"").decode()
                auth = h.get(b"authorization", b"").decode()
                if auth.lower().startswith("bearer "):
                    supplied = supplied or auth[7:]
                if not hmac.compare_digest(supplied.encode(), st.api_key.encode()):
                    r = J({"error": {"code": "unauthorized", "message": "Missing or invalid API key"}}, 401)
                    return await r(scope, receive, send)
            await self.app(scope, receive, send)

    class Headers:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            async def wrapped(msg):
                if msg["type"] == "http.response.start":
                    hdrs = msg.setdefault("headers", [])
                    hdrs += [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                             (b"referrer-policy", b"no-referrer")]
                await send(msg)
            await self.app(scope, receive, wrapped)

    routes = [
        Route("/api/health", health), Route("/api/info", info),
        Route("/api/datasets", upload, methods=["POST"]), Route("/api/datasets", list_ds, methods=["GET"]),
        Route("/api/datasets/{id}", get_ds, methods=["GET"]), Route("/api/datasets/{id}", patch_ds, methods=["PATCH"]),
        Route("/api/datasets/{id}", delete_ds, methods=["DELETE"]),
        Route("/api/datasets/{id}/points", points), Route("/api/datasets/{id}/qa", qa, methods=["POST"]),
        Route("/api/datasets/{id}/ground", ground, methods=["POST"]),
        Route("/api/datasets/{id}/volume", volume_, methods=["POST"]),
        Route("/api/datasets/{id}/cutfill", cutfill, methods=["POST"]),
        Route("/api/datasets/{id}/contours", contours_, methods=["POST"]),
        Route("/api/datasets/{id}/profile", profile_, methods=["POST"]),
        Route("/api/datasets/{id}/sections", sections_, methods=["POST"]),
        Route("/api/datasets/{id}/export/{fmt}", export_ds),
        Route("/api/datasets/{id}/results", results_list),
        Route("/api/results/{rid}", result_get), Route("/api/results/{rid}/report", result_report),
        Route("/api/results/{rid}/download/{fmt}", result_download),
        Route("/api/road/{kind}", road, methods=["POST"]),
    ]
    if FRONTEND.exists():
        routes.append(Mount("/", StaticFiles(directory=str(FRONTEND), html=True), name="frontend"))
    mw = [Middleware(Headers), Middleware(Auth)]
    if st.cors_origins:
        mw.insert(0, Middleware(CORSMiddleware, allow_origins=st.cors_origins, allow_methods=["*"], allow_headers=["*"]))
    app = Starlette(routes=routes, middleware=mw,
                    exception_handlers={PcsError: pcs_error, Exception: other_error})
    app.state.store = store
    return app


def app_factory():
    return create_app()
