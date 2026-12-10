"""Quality assessment, outlier removal and ground classification."""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from .errors import PcsError

ASPRS = {0: "never classified", 1: "unclassified", 2: "ground", 3: "low vegetation", 4: "medium vegetation",
         5: "high vegetation", 6: "building", 7: "low point (noise)", 9: "water"}


def statistical_outliers(xyz: np.ndarray, k: int = 12, std_ratio: float = 3.0, sample: int | None = None):
    """Boolean mask of points flagged as outliers (mean k-NN distance > mu + std_ratio*sigma)."""
    if len(xyz) <= k + 1:
        return np.zeros(len(xyz), bool)
    tree = cKDTree(xyz)
    d, _ = tree.query(xyz if sample is None else xyz[:sample], k=k + 1, workers=-1)
    m = d[:, 1:].mean(axis=1)
    mu, sd = m.mean(), m.std()
    return m > mu + std_ratio * sd


def quality_report(xyz: np.ndarray, unit: str = "m") -> dict:
    n = len(xyz)
    mn, mx = xyz.min(axis=0), xyz.max(axis=0)
    ext = mx - mn
    warnings = []
    # occupied area on a coarse grid
    # cells big enough to hold ~8 points on average, so occupancy is not biased by sampling noise
    bbox = max(ext[0] * ext[1], 1e-9)
    cell = max(float(np.sqrt(bbox * 8.0 / max(n, 1))), float(np.sqrt(bbox / 250_000)), 1e-3)
    ij = np.floor((xyz[:, :2] - mn[:2]) / cell).astype(np.int64)
    nx = ij[:, 0].max() + 1
    occ = np.unique(ij[:, 1] * nx + ij[:, 0])
    area = len(occ) * cell * cell
    density = n / area if area > 0 else float("nan")
    spacing = float(1 / np.sqrt(density)) if density > 0 else float("nan")
    bbox_area = ext[0] * ext[1]
    void_pct = max(0.0, 100.0 * (1 - area / bbox_area)) if bbox_area > 0 else 0.0
    # duplicates (1 mm in xyz)
    sub = xyz if n <= 3_000_000 else xyz[:: int(np.ceil(n / 3_000_000))]
    dup = len(sub) - len(np.unique(np.round(sub, 3), axis=0))
    dup_pct = 100.0 * dup / len(sub)
    # outliers on a deterministic subsample
    ss = xyz if n <= 200_000 else xyz[:: int(np.ceil(n / 200_000))]
    out = statistical_outliers(ss)
    out_pct = 100.0 * out.mean() if len(ss) else 0.0
    z = xyz[:, 2]
    p = np.percentile(z, [0.1, 1, 50, 99, 99.9])
    hist, edges = np.histogram(z, bins=40)
    if mx[0] <= 180 and mn[0] >= -180 and mx[1] <= 90 and mn[1] >= -90 and ext[0] < 5:
        warnings.append("Coordinates look like geographic degrees. Volumes and areas are meaningless unless the data is in a projected (metric/feet) coordinate system.")
    if ext[2] > 0 and ext[2] > 5 * max(ext[0], ext[1]):
        warnings.append("Vertical extent is much larger than the horizontal extent; check units or outliers.")
    if (p[4] - p[3]) > 0.25 * max(p[3] - p[1], 1e-9) and ext[2] > 3 * (p[3] - p[1]):
        warnings.append("A few points are far from the main elevation range (likely noise); consider outlier removal.")
    if dup_pct > 5:
        warnings.append(f"{dup_pct:.1f}% of points are duplicates (1 mm).")
    if out_pct > 2:
        warnings.append(f"About {out_pct:.1f}% of points look like statistical outliers.")
    if void_pct > 30:
        warnings.append(f"{void_pct:.0f}% of the bounding rectangle has no data; surfaces will have voids.")
    return {
        "points": int(n), "bounds_min": mn.tolist(), "bounds_max": mx.tolist(), "extent": ext.tolist(),
        "occupied_area": float(area), "bbox_area": float(bbox_area), "void_pct": void_pct,
        "density_per_unit2": float(density), "nominal_spacing": spacing,
        "duplicate_pct": dup_pct, "outlier_pct": out_pct,
        "z_percentiles": {"p0_1": p[0], "p1": p[1], "p50": p[2], "p99": p[3], "p99_9": p[4]},
        "z_histogram": {"counts": hist.tolist(), "edges": edges.tolist()}, "unit": unit, "warnings": warnings,
    }


def classify_ground(xyz: np.ndarray, cell: float = 1.0, max_window: float = 33.0, slope: float = 0.3,
                    initial_dh: float = 0.2, max_dh: float = 2.5, tolerance: float = 0.3) -> np.ndarray:
    """Progressive morphological ground filter (Zhang et al., 2003).

    Returns a boolean mask (True = ground). Operates on the grid of minimum
    elevations; a cell is rejected when opening with an increasing window drops
    its elevation by more than a slope-dependent threshold.
    """
    if cell <= 0 or max_window < cell:
        raise PcsError("Invalid ground filter parameters")
    mn = xyz[:, :2].min(axis=0)
    ij = np.floor((xyz[:, :2] - mn) / cell).astype(np.int64)
    nx, ny = int(ij[:, 0].max()) + 1, int(ij[:, 1].max()) + 1
    if nx * ny > 40_000_000:
        raise PcsError("Ground filter grid too large; increase the cell size")
    zmin = np.full((ny, nx), np.inf)
    np.minimum.at(zmin, (ij[:, 1], ij[:, 0]), xyz[:, 2])
    empty = ~np.isfinite(zmin)
    if empty.any():
        idx = ndi.distance_transform_edt(empty, return_distances=False, return_indices=True)
        zi = zmin[tuple(idx)]
    else:
        zi = zmin.copy()
    zraw = zmin                       # untouched cell minima, used for the final point test
    zraw_f = zi.copy()                # same, with empty cells filled (for the cell flagging comparison)
    flagged = np.zeros_like(empty)
    windows = []
    k = 0
    while True:
        w = 2 * (2 ** k) + 1
        windows.append(w)
        if w * cell >= max_window:
            break
        k += 1
    prev = 1
    for w in windows:
        dh = min(max_dh, initial_dh + slope * (w - prev) * cell)
        opened = ndi.maximum_filter(ndi.minimum_filter(zi, size=w, mode="nearest"), size=w, mode="nearest")
        # Compare with the ORIGINAL minima (not the previously lowered surface): otherwise a smooth mound
        # can be eroded in many sub-threshold steps and never be flagged.
        flagged |= (zraw_f - opened) > dh
        zi = opened
        prev = w
    # The opened surface only decides which CELLS are rejected. Points are then judged against the true
    # minimum of their own cell, so a wide window cannot push the reference below real, curved terrain.
    cell_ok = ~flagged[ij[:, 1], ij[:, 0]]
    return cell_ok & ((xyz[:, 2] - zraw[ij[:, 1], ij[:, 0]]) <= tolerance)


def height_above_ground(xyz: np.ndarray, ground: np.ndarray, cell: float) -> np.ndarray:
    """Height of every point above a TIN through the ground points."""
    from .surface import TIN, grid_reduce
    g = grid_reduce(xyz[ground], cell, "mean")
    tin = TIN.build(g, max_edge=max(cell * 40, 50.0))
    zg = tin.z_at(xyz[:, 0], xyz[:, 1])
    nn = ~np.isfinite(zg)
    if nn.any():
        t = cKDTree(g[:, :2])
        _, j = t.query(xyz[nn, :2])
        zg[nn] = g[j, 2]
    return xyz[:, 2] - zg


def compare_ground(ref_cls: np.ndarray, test_ground: np.ndarray, xy: np.ndarray | None = None,
                   ref_ground_codes=(2,), map_size: int = 160, class_names: dict | None = None) -> dict:
    """Score a ground/non-ground result against classes already present in a file.

    The reference is the file's own classification (ASPRS 2 = ground). Points the file left
    unclassified (0 or 1) are NOT scored, since the reference makes no claim about them; they are
    reported separately. Returns the confusion counts, precision/recall/F1/overall agreement, a
    breakdown of where false ground and missed ground fall by reference class, and an optional
    plan-view grid of disagreement.
    """
    ref_cls = np.asarray(ref_cls)
    test_ground = np.asarray(test_ground, bool)
    if ref_cls.shape != test_ground.shape:
        raise ValueError("reference and test must have the same length")
    names = {**ASPRS, **(class_names or {})}
    nm = lambda c: names.get(int(c), f"class {int(c)}")
    ref_g = np.isin(ref_cls, ref_ground_codes)
    scored = ~np.isin(ref_cls, (0, 1)) | ref_g
    tp = int((test_ground & ref_g & scored).sum())
    fp = int((test_ground & ~ref_g & scored).sum())          # I say ground, file says not
    fn = int((~test_ground & ref_g & scored).sum())          # file says ground, I miss it
    tn = int((~test_ground & ~ref_g & scored).sum())
    n = tp + fp + fn + tn
    div = lambda a, b: float(a / b) if b else None
    prec, rec = div(tp, tp + fp), div(tp, tp + fn)
    out = {"scored_points": n, "unscored_unclassified": int((~scored).sum()),
           "both_ground": tp, "false_ground": fp, "missed_ground": fn, "both_non_ground": tn,
           "agreement_pct": 100 * div(tp + tn, n) if n else None,
           "precision_pct": 100 * prec if prec is not None else None,
           "recall_pct": 100 * rec if rec is not None else None,
           "f1_pct": 100 * 2 * prec * rec / (prec + rec) if prec and rec else None,
           "reference_ground": int((ref_g & scored).sum()), "test_ground": int((test_ground & scored).sum())}
    fp_by, fn_by = {}, {}
    m = test_ground & ~ref_g & scored
    for c in np.unique(ref_cls[m]):
        fp_by[nm(c)] = int((m & (ref_cls == c)).sum())
    m = ~test_ground & ref_g & scored
    out["missed_ground_note"] = "file's ground points that the filter did not keep"
    out["false_ground_by_class"] = dict(sorted(fp_by.items(), key=lambda kv: -kv[1]))
    out["unclassified_called_ground"] = int((test_ground & ~scored).sum())
    if xy is not None and len(xy) == len(ref_cls) and n:
        xy = np.asarray(xy)
        mn, mx = xy.min(0), xy.max(0)
        span = np.maximum(mx - mn, 1e-9)
        cell = max(span) / map_size
        nx, ny = int(span[0] / cell) + 1, int(span[1] / cell) + 1
        ix = np.minimum(((xy[:, 0] - mn[0]) / cell).astype(np.int64), nx - 1)
        iy = np.minimum(((xy[:, 1] - mn[1]) / cell).astype(np.int64), ny - 1)
        flat = iy * nx + ix
        cnt = np.bincount(flat[scored], minlength=nx * ny).astype(float)
        bad_fp = np.bincount(flat[test_ground & ~ref_g & scored], minlength=nx * ny).astype(float)
        bad_fn = np.bincount(flat[~test_ground & ref_g & scored], minlength=nx * ny).astype(float)
        with np.errstate(invalid="ignore", divide="ignore"):
            v = np.where(cnt > 0, (bad_fp - bad_fn) / cnt, np.nan)      # +1 all false ground, -1 all missed
        out["map"] = {"nx": nx, "ny": ny, "x0": float(mn[0]), "y0": float(mn[1]), "cell": float(cell),
                      "values": [None if not np.isfinite(a) else round(float(a), 3) for a in v]}
    return out
