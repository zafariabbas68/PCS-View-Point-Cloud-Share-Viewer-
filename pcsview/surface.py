"""Triangulated surface (TIN) with exact volume integration.

Everything is computed in a local frame (coordinates minus a centre) for
numerical stability, but all public methods take/return absolute coordinates.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.spatial import Delaunay, QhullError, cKDTree

from .errors import PcsError


def grid_reduce(xyz: np.ndarray, cell: float, how: str = "mean") -> np.ndarray:
    """Collapse points to one per XY cell (mean / min / max z). Returns (M,3)."""
    if cell <= 0:
        return xyz
    mn = xyz[:, :2].min(axis=0)
    ij = np.floor((xyz[:, :2] - mn) / cell).astype(np.int64)
    nx = ij[:, 0].max() + 1
    key = ij[:, 1] * nx + ij[:, 0]
    order = np.argsort(key, kind="stable")
    key_s = key[order]
    starts = np.flatnonzero(np.r_[True, key_s[1:] != key_s[:-1]])
    out = np.empty((len(starts), 3))
    xs, ys, zs = xyz[order, 0], xyz[order, 1], xyz[order, 2]
    counts = np.diff(np.r_[starts, len(key_s)])
    out[:, 0] = np.add.reduceat(xs, starts) / counts
    out[:, 1] = np.add.reduceat(ys, starts) / counts
    if how == "min":
        out[:, 2] = np.minimum.reduceat(zs, starts)
    elif how == "max":
        out[:, 2] = np.maximum.reduceat(zs, starts)
    else:
        out[:, 2] = np.add.reduceat(zs, starts) / counts
    return out


def auto_cell(xyz: np.ndarray, target_points: int) -> float:
    """Cell size so a gridded surface has about `target_points` points at most."""
    mn, mx = xyz[:, :2].min(axis=0), xyz[:, :2].max(axis=0)
    area = max((mx[0] - mn[0]) * (mx[1] - mn[1]), 1e-12)
    return float(np.sqrt(area / target_points))


def pos_part_integral(h: np.ndarray, area: np.ndarray) -> np.ndarray:
    """Exact per-triangle integral of max(h, 0) where h is linear over the triangle.

    h: (T,3) vertex values, area: (T,) plan areas. Piecewise cases follow from the
    geometry of the zero-crossing line cutting a linear function on a triangle.
    """
    pos = h > 0
    npos = pos.sum(axis=1)
    out = np.zeros(len(h))
    # all positive: area * mean
    m3 = npos == 3
    out[m3] = area[m3] * h[m3].mean(axis=1)
    # one positive vertex: small triangle cut off, integral = area*hp^3 / (3 (hp-ha)(hp-hb))
    m1 = npos == 1
    if m1.any():
        hh = h[m1]
        p = pos[m1]
        hp = hh[p]
        ho = hh[~p].reshape(-1, 2)
        out[m1] = area[m1] * hp ** 3 / (3.0 * (hp - ho[:, 0]) * (hp - ho[:, 1]))
    # two positive vertices: total integral + the single negative-vertex wedge
    m2 = npos == 2
    if m2.any():
        hh = h[m2]
        p = pos[m2]
        hn = hh[~p]
        hpp = hh[p].reshape(-1, 2)
        wedge = (-hn) ** 3 / (3.0 * (hpp[:, 0] - hn) * (hpp[:, 1] - hn))
        out[m2] = area[m2] * (hh.mean(axis=1) + wedge)
    return out


def points_in_polygon(x: np.ndarray, y: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Even-odd ray casting, vectorised over points."""
    inside = np.zeros(x.shape, bool)
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if yi != yj:
            cond = (yi > y) != (yj > y)
            xint = (xj - xi) * (y - yi) / (yj - yi) + xi
            inside ^= cond & (x < xint)
        j = i
    return inside


def polygon_area(poly: np.ndarray) -> float:
    x, y = poly[:, 0], poly[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


@dataclass
class TIN:
    origin: np.ndarray          # (3,) local frame centre
    pts: np.ndarray             # (n,3) local coordinates
    tri: np.ndarray             # (T,3) kept triangles
    delaunay: Delaunay
    simplex_ok: np.ndarray      # (all simplices,) bool: simplex kept
    stats: dict

    @classmethod
    def build(cls, xyz: np.ndarray, max_edge: float | None = None, max_edge_factor: float = 6.0) -> "TIN":
        if len(xyz) < 3:
            raise PcsError("Need at least 3 points to build a surface")
        origin = np.array([xyz[:, 0].mean(), xyz[:, 1].mean(), 0.0])
        loc = xyz - origin
        # drop duplicate XY (1 micro-unit) keeping the first
        _, uniq = np.unique(np.round(loc[:, :2], 6), axis=0, return_index=True)
        if len(uniq) < len(loc):
            loc = loc[np.sort(uniq)]
        try:
            d = Delaunay(loc[:, :2])
        except QhullError as e:
            raise PcsError(f"Could not triangulate points (collinear or degenerate): {e}")
        simp = d.simplices
        a, b, c = loc[simp[:, 0]], loc[simp[:, 1]], loc[simp[:, 2]]
        area = 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
        e = np.stack([np.hypot(*(b - a)[:, :2].T), np.hypot(*(c - b)[:, :2].T), np.hypot(*(a - c)[:, :2].T)], axis=1)
        emax = e.max(axis=1)
        auto = max_edge is None
        if auto:
            max_edge = max_edge_factor * float(np.median(e))
        ok = (area > 1e-12) & (emax <= max_edge)
        stats = {
            "points": int(len(loc)), "triangles": int(ok.sum()),
            "dropped_long_edge": int(((emax > max_edge) & (area > 1e-12)).sum()),
            "dropped_degenerate": int((area <= 1e-12).sum()),
            "max_edge_m": float(max_edge), "max_edge_auto": bool(auto),
            "median_edge_m": float(np.median(e)),
        }
        return cls(origin, loc, simp[ok], d, ok, stats)

    # -- geometry -------------------------------------------------------------
    def _tri_xy_area(self):
        a, b, c = (self.pts[self.tri[:, i]] for i in range(3))
        return 0.5 * np.abs((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))

    def area_2d(self) -> float:
        return float(self._tri_xy_area().sum())

    def area_3d(self) -> float:
        a, b, c = (self.pts[self.tri[:, i]] for i in range(3))
        return float(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum())

    def bounds(self):
        mn = self.pts.min(axis=0) + self.origin
        mx = self.pts.max(axis=0) + self.origin
        return mn, mx

    def vertices_abs(self) -> np.ndarray:
        return self.pts + self.origin

    def z_at(self, x, y) -> np.ndarray:
        """Linear interpolation on the TIN; NaN outside the kept triangulation."""
        x = np.asarray(x, float)
        y = np.asarray(y, float)
        shape = x.shape
        q = np.column_stack([(x - self.origin[0]).ravel(), (y - self.origin[1]).ravel()])
        out = np.full(len(q), np.nan)
        step = 1_000_000
        d = self.delaunay
        for a in range(0, len(q), step):
            qq = q[a:a + step]
            s = d.find_simplex(qq, tol=1e-10)
            good = s >= 0
            good[good] = self.simplex_ok[s[good]]
            if not good.any():
                continue
            ss = s[good]
            T = d.transform[ss]
            r = np.einsum("ijk,ik->ij", T[:, :2, :], qq[good] - T[:, 2, :])
            bary = np.column_stack([r, 1 - r.sum(axis=1)])
            zv = self.pts[d.simplices[ss], 2]
            out[a:a + step][good] = (bary * zv).sum(axis=1)
        return out.reshape(shape)

    def sample_grid(self, x0: float, y0: float, cell: float, nx: int, ny: int) -> np.ndarray:
        """Z at cell centres; result shape (ny, nx), row 0 = y0 + cell/2."""
        xs = x0 + (np.arange(nx) + 0.5) * cell
        ys = y0 + (np.arange(ny) + 0.5) * cell
        X, Y = np.meshgrid(xs, ys)
        return self.z_at(X, Y)

    # -- exact volume against a plane ------------------------------------------
    def volumes_vs_plane(self, a: float, b: float = 0.0, c: float = 0.0) -> dict:
        """Exact volumes between the TIN and the plane z = a + b*x + c*y (absolute x,y).

        above = volume where TIN is above plane (material to cut)
        below = volume where TIN is below plane (space to fill)
        """
        xy = self.pts[:, :2] + self.origin[:2]
        plane = a + b * xy[:, 0] + c * xy[:, 1]
        h_v = self.pts[:, 2] - plane
        h = h_v[self.tri]
        area = self._tri_xy_area()
        above = pos_part_integral(h, area).sum()
        below = pos_part_integral(-h, area).sum()
        return {"above": float(above), "below": float(below), "area_2d": float(area.sum())}
