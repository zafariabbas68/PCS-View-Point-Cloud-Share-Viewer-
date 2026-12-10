"""Stockpile and earthwork volumes.

Conventions (stated in every report):
  cut  = material where the existing surface is ABOVE the reference (to be removed)
  fill = material required where the existing surface is BELOW the reference
  net  = cut - fill   (positive = surplus to export)
"""
from __future__ import annotations

import numpy as np

from .errors import PcsError
from .surface import TIN, points_in_polygon, polygon_area


def _poly(polygon):
    p = np.asarray(polygon, float)
    if p.ndim != 2 or p.shape[1] != 2 or len(p) < 3:
        raise PcsError("Boundary polygon needs at least 3 [x, y] vertices")
    if np.hypot(*(p[0] - p[-1])) < 1e-9:
        p = p[:-1]
    if polygon_area(p) < 1e-9:
        raise PcsError("Boundary polygon has zero area")
    return p


def _grid_for(poly_or_bounds, cell, max_cells):
    if cell <= 0:
        raise PcsError("Cell size must be positive")
    mn, mx = poly_or_bounds
    nx = int(np.ceil((mx[0] - mn[0]) / cell))
    ny = int(np.ceil((mx[1] - mn[1]) / cell))
    if nx * ny > max_cells:
        raise PcsError(f"Grid of {nx}x{ny} cells exceeds the limit ({max_cells}). Use a larger cell size.")
    return max(nx, 1), max(ny, 1)


def ring_points(tin: TIN, poly: np.ndarray, spacing: float) -> np.ndarray:
    """Sample the TIN along the closed polygon boundary every `spacing` units."""
    pts = []
    closed = np.vstack([poly, poly[:1]])
    for a, b in zip(closed[:-1], closed[1:]):
        L = float(np.hypot(*(b - a)))
        n = max(int(np.ceil(L / spacing)), 1)
        t = np.arange(n) / n
        pts.append(a + np.outer(t, b - a))
    xy = np.vstack(pts)
    z = tin.z_at(xy[:, 0], xy[:, 1])
    ok = np.isfinite(z)
    return np.column_stack([xy[ok], z[ok]])


def fit_plane(p: np.ndarray, trim: float = 2.5, floor: float = 1e-3):
    """Robust least-squares plane z = a + b x + c y (iteratively re-weighted by trimming).

    Points with residual > trim * sigma are excluded (sigma from the MAD, never below `floor`),
    repeated until the inlier set is stable. Returns ((a, b, c), rms_of_inliers, n_inliers, rms_of_all_points).
    """
    c0 = p[:, :2].mean(axis=0)
    A = np.column_stack([np.ones(len(p)), p[:, 0] - c0[0], p[:, 1] - c0[1]])
    keep = np.ones(len(p), bool)
    coef = None
    for _ in range(8):
        coef, *_ = np.linalg.lstsq(A[keep], p[keep, 2], rcond=None)
        res = p[:, 2] - A @ coef
        sigma = max(1.4826 * np.median(np.abs(res[keep] - np.median(res[keep]))), floor)
        new = np.abs(res) <= trim * sigma
        if new.sum() < max(3, len(p) // 2) or np.array_equal(new, keep):
            break
        keep = new
    res = p[keep, 2] - A[keep] @ coef
    rms_all = float(np.sqrt(np.mean((p[:, 2] - A @ coef) ** 2)))
    a = coef[0] - coef[1] * c0[0] - coef[2] * c0[1]   # back to absolute x,y
    return (float(a), float(coef[1]), float(coef[2])), float(np.sqrt(np.mean(res ** 2))), int(keep.sum()), rms_all


def stockpile_volume(tin: TIN, polygon=None, base: dict | None = None, cell: float | None = None,
                     max_cells: int = 25_000_000) -> dict:
    """Volume of the surface above a base.

    base: {"type":"elevation","value":z} | {"type":"plane"} (fit through boundary ring)
          | {"type":"lowest"} (lowest ring point) | {"type":"triangulated"} (TIN through ring)
    Without a polygon only {"type":"elevation"} is available and the integral is exact.
    """
    base = base or {"type": "plane" if polygon is not None else "elevation"}
    btype = base.get("type", "elevation")
    warnings = []
    if polygon is None:
        if btype != "elevation":
            raise PcsError("A boundary polygon is required for this base type")
        z0 = float(base["value"]) if base.get("value") is not None else float(tin.pts[:, 2].min())
        if base.get("value") is None:
            warnings.append("No base elevation given: used the lowest surface point. Provide a real base for a defensible volume.")
        v = tin.volumes_vs_plane(z0)
        return {
            "method": "exact TIN integration against horizontal plane",
            "volume_above_base": v["above"], "volume_below_base": v["below"],
            "net_above_minus_below": v["above"] - v["below"],
            "plan_area": v["area_2d"], "surface_area_3d": tin.area_3d(),
            "base": {"type": "elevation", "elevation": z0}, "grid_cell": None,
            "convergence_pct": 0.0, "warnings": warnings,
        }

    poly = _poly(polygon)
    pmn, pmx = poly.min(axis=0), poly.max(axis=0)
    if cell is None:
        cell = max(tin.stats["median_edge_m"] / 2.0, float(max(pmx - pmn)) / 1500.0)

    def run(cs):
        nx, ny = _grid_for((pmn, pmx), cs, max_cells)
        zs = tin.sample_grid(pmn[0], pmn[1], cs, nx, ny)
        xs = pmn[0] + (np.arange(nx) + 0.5) * cs
        ys = pmn[1] + (np.arange(ny) + 0.5) * cs
        X, Y = np.meshgrid(xs, ys)
        inside = points_in_polygon(X, Y, poly)
        return zs, X, Y, inside, cs

    zs, X, Y, inside, cs = run(cell)
    ring = ring_points(tin, poly, max(cell, tin.stats["median_edge_m"] / 2))
    info_base = {"type": btype}
    if btype == "elevation":
        if base.get("value") is None:
            raise PcsError("base.value is required for an elevation base")
        zb = np.full_like(zs, float(base["value"]))
        info_base["elevation"] = float(base["value"])
    else:
        if len(ring) < 3:
            raise PcsError("The boundary lies outside the surface; cannot derive a base from it")
        if len(ring) < 0.8 * max(len(poly), 3):
            warnings.append("Part of the boundary lies outside the surface data")
        info_base["ring_points"] = int(len(ring))
        info_base["ring_z_min"], info_base["ring_z_max"] = float(ring[:, 2].min()), float(ring[:, 2].max())
        (pa, pb, pc), rms_in, n_in, rms_all = fit_plane(ring)
        info_base["ring_rms_about_plane"] = rms_all
        info_base["ring_inlier_pct"] = 100.0 * n_in / len(ring)
        if rms_all > 0.15 and btype in ("plane", "triangulated"):
            warnings.append(f"The boundary ring is not planar (RMS {rms_all:.2f} about the best plane, elevation range "
                            f"{ring[:, 2].max() - ring[:, 2].min():.2f}). Ground under the pile cannot be observed, so the base and "
                            "the volume are uncertain; see volume_uncertainty_estimate.")
        if info_base["ring_inlier_pct"] < 90 and btype == "plane":
            warnings.append(f"{100 - info_base['ring_inlier_pct']:.0f}% of boundary points were treated as outliers by the plane fit; check the boundary.")
        if btype == "lowest":
            warnings.append("A lowest-point base is only appropriate for level ground; it overstates volume on sloping ground.")
        if btype == "lowest":
            zb = np.full_like(zs, float(ring[:, 2].min()))
            info_base["elevation"] = float(ring[:, 2].min())
        elif btype == "plane":
            a, b, c, rms, nu = pa, pb, pc, rms_in, n_in
            zb = a + b * X + c * Y
            info_base.update({"plane": {"a": a, "b": b, "c": c}, "fit_rms": rms, "ring_points_used": nu,
                              "tilt_deg": float(np.degrees(np.arctan(np.hypot(b, c))))})
        elif btype == "triangulated":
            from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
            lin = LinearNDInterpolator(ring[:, :2], ring[:, 2])
            zb = lin(X, Y)
            nan = ~np.isfinite(zb)
            if nan.any():
                zb[nan] = NearestNDInterpolator(ring[:, :2], ring[:, 2])(X[nan], Y[nan])
            info_base["method"] = "linear interpolation between boundary points"
        else:
            raise PcsError(f"Unknown base type '{btype}'")

    def integrate(zs, zb, inside, cs):
        valid = inside & np.isfinite(zs)
        d = np.where(valid, zs - zb, 0.0)
        return float(np.maximum(d, 0).sum() * cs * cs), float(np.maximum(-d, 0).sum() * cs * cs), float(valid.sum() * cs * cs)

    above, below, covered = integrate(zs, zb, inside, cs)
    # convergence: recompute at half resolution
    conv = None
    try:
        zs2, X2, Y2, inside2, cs2 = run(cs / 2)
        if btype == "elevation":
            zb2 = np.full_like(zs2, info_base["elevation"])
        elif btype == "lowest":
            zb2 = np.full_like(zs2, info_base["elevation"])
        elif btype == "plane":
            p = info_base["plane"]
            zb2 = p["a"] + p["b"] * X2 + p["c"] * Y2
        else:
            from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
            zb2 = LinearNDInterpolator(ring[:, :2], ring[:, 2])(X2, Y2)
            nn = ~np.isfinite(zb2)
            if nn.any():
                zb2[nn] = NearestNDInterpolator(ring[:, :2], ring[:, 2])(X2[nn], Y2[nn])
        above2, below2, covered2 = integrate(zs2, zb2, inside2, cs2)
        conv = abs(above2 - above) / above2 * 100.0 if above2 > 0 else 0.0
        above_ref, below_ref, covered_ref, cs_ref = above2, below2, covered2, cs / 2
    except PcsError:
        above_ref, below_ref, covered_ref, cs_ref = above, below, covered, cs
    ptot = polygon_area(poly)
    cov = covered_ref / ptot * 100.0 if ptot > 0 else 0.0
    if cov < 95:
        warnings.append(f"Only {cov:.1f}% of the boundary area is covered by surface data (voids or gaps); volume is understated.")
    if conv is not None and conv > 1.0:
        warnings.append(f"Volume changes {conv:.2f}% when the cell size is halved; use a smaller cell for a converged result.")
    return {
        "method": "grid integration of (surface - base) over the boundary, cell-centre sampling of the TIN",
        "volume_above_base": above_ref, "volume_above_base_coarse": above,
        "volume_below_base": below_ref, "net_above_minus_below": above_ref - below_ref,
        "plan_area": covered_ref, "boundary_area": ptot, "coverage_pct": cov,
        "surface_area_3d": tin.area_3d(), "base": info_base,
        "grid_cell": cs_ref, "convergence_pct": conv if conv is not None else 0.0,
        "volume_uncertainty_estimate": (info_base.get("ring_rms_about_plane", 0.0) * covered_ref) if btype != "elevation" else None,
        "uncertainty_note": "Rough 1-sigma estimate: base-height scatter around the best-fit plane times covered area. "
                            "It does not include scanner/registration error." if btype != "elevation" else None,
        "warnings": warnings,
    }


# ----------------------------------------------------------------------------
# Cut / fill between two surfaces
# ----------------------------------------------------------------------------
def design_z(design: dict, tin_lookup=None):
    """Return f(X,Y)->Z for a design definition."""
    t = design.get("type", "elevation")
    if t == "elevation":
        v = float(design["value"])
        return lambda X, Y: np.full(np.shape(X), v)
    if t == "plane":
        a, b, c = float(design["a"]), float(design.get("b", 0.0)), float(design.get("c", 0.0))
        return lambda X, Y: a + b * X + c * Y
    if t == "surface":
        tin = design["tin"]
        return lambda X, Y: tin.z_at(X, Y)
    raise PcsError(f"Unknown design type '{t}'")


def cut_fill(existing: TIN, design: dict, polygon=None, cell: float | None = None,
             max_cells: int = 25_000_000, preview_size: int = 160) -> dict:
    warnings = []
    # exact route: horizontal/sloped plane, no polygon
    if polygon is None and design.get("type") in ("elevation", "plane"):
        if design["type"] == "elevation":
            a, b, c = float(design["value"]), 0.0, 0.0
        else:
            a, b, c = float(design["a"]), float(design.get("b", 0.0)), float(design.get("c", 0.0))
        v = existing.volumes_vs_plane(a, b, c)
        res = {
            "method": "exact TIN integration against design plane",
            "cut": v["above"], "fill": v["below"], "net_cut_minus_fill": v["above"] - v["below"],
            "area": v["area_2d"], "grid_cell": None, "convergence_pct": 0.0, "warnings": warnings,
        }
        res["preview"] = _preview(existing, design_z(design), None, existing.stats["median_edge_m"], preview_size)
        return res

    f = design_z(design)
    if polygon is not None:
        poly = _poly(polygon)
        mn, mx = poly.min(axis=0), poly.max(axis=0)
    else:
        poly = None
        mn, mx = existing.bounds()
        mn, mx = mn[:2], mx[:2]
    if cell is None:
        cell = max(existing.stats["median_edge_m"] / 2, float(max(mx - mn)) / 1500.0)

    def run(cs):
        nx, ny = _grid_for((mn, mx), cs, max_cells)
        xs = mn[0] + (np.arange(nx) + 0.5) * cs
        ys = mn[1] + (np.arange(ny) + 0.5) * cs
        X, Y = np.meshgrid(xs, ys)
        ze = existing.z_at(X, Y)
        zd = f(X, Y)
        valid = np.isfinite(ze) & np.isfinite(zd)
        if poly is not None:
            valid &= points_in_polygon(X, Y, poly)
        d = np.where(valid, ze - zd, 0.0)
        return float(np.maximum(d, 0).sum() * cs * cs), float(np.maximum(-d, 0).sum() * cs * cs), float(valid.sum() * cs * cs), d, valid

    c1, f1, area1, d1, valid1 = run(cell)
    conv = None
    try:
        c2, f2, area2, d2, valid2 = run(cell / 2)
        denom = max(c2 + f2, 1e-12)
        conv = abs((c2 + f2) - (c1 + f1)) / denom * 100
        cut_v, fill_v, area, d, valid, cs = c2, f2, area2, d2, valid2, cell / 2
    except PcsError:
        cut_v, fill_v, area, d, valid, cs = c1, f1, area1, d1, valid1, cell
    ref_area = polygon_area(poly) if poly is not None else existing.area_2d()
    cov = area / ref_area * 100 if ref_area else 0
    if cov < 95:
        warnings.append(f"Existing and design surfaces overlap on only {cov:.1f}% of the area; volumes cover that part only.")
    if conv is not None and conv > 1.0:
        warnings.append(f"Cut+fill changes {conv:.2f}% when the cell size is halved; use a smaller cell.")
    # preview raster from the coarse run
    nyp, nxp = d1.shape
    stride = max(1, int(np.ceil(max(nxp, nyp) / preview_size)))
    pv = np.where(valid1, d1, np.nan)[::stride, ::stride]
    return {
        "method": "grid integration of (existing - design), cell-centre sampling of both surfaces",
        "cut": cut_v, "fill": fill_v, "net_cut_minus_fill": cut_v - fill_v, "area": area,
        "coverage_pct": cov, "grid_cell": cs, "convergence_pct": conv or 0.0, "warnings": warnings,
        "preview": {"x0": float(mn[0]), "y0": float(mn[1]), "cell": float(cell * stride),
                    "nx": int(pv.shape[1]), "ny": int(pv.shape[0]),
                    "values": [None if not np.isfinite(v) else round(float(v), 3) for v in pv.ravel()]},
    }


def _preview(tin, f, poly, cell, size):
    mn, mx = tin.bounds()
    span = max(mx[0] - mn[0], mx[1] - mn[1])
    cs = span / size
    nx, ny = int(np.ceil((mx[0] - mn[0]) / cs)), int(np.ceil((mx[1] - mn[1]) / cs))
    xs = mn[0] + (np.arange(nx) + 0.5) * cs
    ys = mn[1] + (np.arange(ny) + 0.5) * cs
    X, Y = np.meshgrid(xs, ys)
    d = tin.z_at(X, Y) - f(X, Y)
    return {"x0": float(mn[0]), "y0": float(mn[1]), "cell": float(cs), "nx": nx, "ny": ny,
            "values": [None if not np.isfinite(v) else round(float(v), 3) for v in d.ravel()]}
