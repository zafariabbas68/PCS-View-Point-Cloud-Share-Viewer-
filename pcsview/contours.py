"""Exact contour lines on a TIN (marching triangles) with edge-keyed chaining.

Each contour crossing lies on a TIN edge identified by its vertex pair, so
neighbouring segments join exactly (no floating point matching).
"""
from __future__ import annotations

import numpy as np

from .errors import PcsError
from .surface import TIN


def _chaikin(pts: np.ndarray, closed: bool, iters: int) -> np.ndarray:
    for _ in range(iters):
        if closed:
            p = pts[:-1]
            q = np.roll(p, -1, axis=0)
            new = np.empty((2 * len(p), 2))
            new[0::2] = 0.75 * p + 0.25 * q
            new[1::2] = 0.25 * p + 0.75 * q
            pts = np.vstack([new, new[:1]])
        else:
            new = [pts[0]]
            for a, b in zip(pts[:-1], pts[1:]):
                new += [0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b]
            new.append(pts[-1])
            pts = np.array(new)
    return pts


def contour_levels(zmin: float, zmax: float, interval: float):
    if interval <= 0:
        raise PcsError("Contour interval must be positive")
    first = np.ceil(zmin / interval) * interval
    n = int(np.floor((zmax - first) / interval + 1e-9)) + 1
    if n > 5000:
        raise PcsError(f"Interval {interval} would create {n} contour levels; use a larger interval")
    return first + interval * np.arange(max(n, 0))


def contours(tin: TIN, interval: float, index_every: int = 5, smooth: int = 0, base: float = 0.0):
    """Return list of {elevation, closed, is_index, points:[[x,y],...]} in absolute coordinates."""
    z = tin.pts[:, 2]
    levels = contour_levels(float(z.min()) - base, float(z.max()) - base, interval) + base
    tol = 1e-9 * max(float(np.ptp(z)), 1.0)
    # a level equal to the global min/max only touches the surface at its extremes (a point or an edge)
    levels = levels[(levels > float(z.min()) + tol) & (levels < float(z.max()) - tol)]
    tri = tin.tri
    N = len(tin.pts)
    eps = 1e-9 * max(float(np.ptp(z)), 1.0)
    out = []
    for level in levels:
        h = z[tri] - level
        h = np.where(np.abs(h) < eps, eps, h)        # keep vertices strictly off the level
        s = h > 0
        crossing = ~(s.all(axis=1) | (~s).all(axis=1))
        if not crossing.any():
            continue
        T = tri[crossing]
        hh = h[crossing]
        ss = s[crossing]
        # edge k joins vertex k and (k+1)%3
        ea = np.stack([T[:, 0], T[:, 1], T[:, 2]], axis=1)
        eb = np.stack([T[:, 1], T[:, 2], T[:, 0]], axis=1)
        cr = ss != np.roll(ss, -1, axis=1)               # (m,3) True when edge crosses
        order = np.argsort(~cr, axis=1, kind="stable")[:, :2]  # the two crossing edges
        rows = np.arange(len(T))[:, None]
        va, vb = ea[rows, order], eb[rows, order]         # (m,2)
        ha = np.take_along_axis(hh, order, axis=1)
        hb = np.take_along_axis(np.roll(hh, -1, axis=1), order, axis=1)
        t = ha / (ha - hb)
        pa, pb = tin.pts[va][..., :2], tin.pts[vb][..., :2]
        xy = pa + t[..., None] * (pb - pa)               # (m,2,2)
        key = np.minimum(va, vb).astype(np.int64) * N + np.maximum(va, vb)   # (m,2)
        # chain segments through shared edge keys
        adj: dict = {}
        for i in range(len(T)):
            k0, k1 = int(key[i, 0]), int(key[i, 1])
            adj.setdefault(k0, []).append((i, 0))
            adj.setdefault(k1, []).append((i, 1))
        used = np.zeros(len(T), bool)

        def walk(start_seg, start_end):
            """Walk from segment's end `start_end` outward."""
            pts = []
            seg, end = start_seg, start_end
            while True:
                used[seg] = True
                pts.append(xy[seg, end])
                k = int(key[seg, end])
                nxt = [(s2, e2) for (s2, e2) in adj[k] if s2 != seg and not used[s2]]
                if not nxt:
                    return pts, k
                seg, e2 = nxt[0]
                end = 1 - e2   # entry point is the shared crossing, already appended
        # open chains first: start at endpoints whose edge has only one segment
        ends = [k for k, v in adj.items() if len(v) == 1]
        lines = []
        for k in ends:
            seg, e = adj[k][0]
            if used[seg]:
                continue
            first = xy[seg, e]
            body, _ = walk(seg, 1 - e)
            lines.append((np.vstack([first] + body), False))
        for i in range(len(T)):
            if used[i]:
                continue
            first = xy[i, 0]
            body, _ = walk(i, 1)
            # the walk ends on the crossing it started from, so the ring is already closed
            lines.append((np.vstack([first] + body), True))
        for pts, closed in lines:
            pts = pts + tin.origin[:2]
            if smooth > 0 and len(pts) > 3:
                pts = _chaikin(pts, closed, smooth)
            idx = abs(round((level - base) / interval)) % max(index_every, 1) == 0 if index_every else False
            out.append({"elevation": float(level), "closed": closed, "is_index": bool(idx),
                        "points": pts.tolist()})
    return out


def to_geojson(lines, crs_epsg: int | None = None) -> dict:
    feats = [{
        "type": "Feature",
        "properties": {"elevation": c["elevation"], "index": c["is_index"], "closed": c["closed"]},
        "geometry": {"type": "LineString", "coordinates": [[x, y, c["elevation"]] for x, y in c["points"]]},
    } for c in lines]
    fc = {"type": "FeatureCollection", "features": feats}
    if crs_epsg:
        fc["crs"] = {"type": "name", "properties": {"name": f"urn:ogc:def:crs:EPSG::{crs_epsg}"}}
    return fc
