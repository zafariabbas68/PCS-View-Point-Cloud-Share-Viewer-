"""Alignments, longitudinal profiles, cross-sections and earthwork quantities.

Earthwork volumes use the average-end-area method between consecutive stations
(standard practice; slightly over/under-estimates on tight curves).
Design sections: vertical profile (straight grades between PVIs), a symmetric or
asymmetric template with cross-falls, and cut/fill side slopes that "daylight"
to the existing ground.
"""
from __future__ import annotations

import numpy as np

from .errors import PcsError
from .surface import TIN


class Alignment:
    def __init__(self, vertices, station_start: float = 0.0):
        v = np.asarray(vertices, float)
        if v.ndim != 2 or v.shape[1] != 2 or len(v) < 2:
            raise PcsError("Alignment needs at least 2 [x, y] vertices")
        keep = np.r_[True, np.hypot(*np.diff(v, axis=0).T) > 1e-9]
        v = v[keep]
        if len(v) < 2:
            raise PcsError("Alignment vertices are coincident")
        self.v = v
        self.seg = np.diff(v, axis=0)
        self.seg_len = np.hypot(*self.seg.T)
        self.cum = np.r_[0.0, np.cumsum(self.seg_len)]
        self.length = float(self.cum[-1])
        self.s0 = float(station_start)

    def locate(self, s: np.ndarray):
        """(x, y, tx, ty) at chainage s (0..length). Tangent is the segment direction; at interior
        vertices it is the bisector so that cross-sections are not skewed."""
        s = np.clip(np.asarray(s, float), 0, self.length)
        i = np.clip(np.searchsorted(self.cum, s, side="right") - 1, 0, len(self.seg) - 1)
        t = (s - self.cum[i]) / self.seg_len[i]
        xy = self.v[i] + self.seg[i] * t[:, None]
        tan = self.seg[i] / self.seg_len[i][:, None]
        # at a vertex use the mean of the two adjacent directions
        for k in range(1, len(self.cum) - 1):
            m = np.abs(s - self.cum[k]) < 1e-9
            if m.any():
                a = self.seg[k - 1] / self.seg_len[k - 1]
                b = self.seg[k] / self.seg_len[k]
                bis = a + b
                nrm = np.hypot(*bis)
                tan[m] = bis / nrm if nrm > 1e-12 else b
        return xy[:, 0], xy[:, 1], tan[:, 0], tan[:, 1]

    def stations(self, spacing: float, include_vertices: bool = True) -> np.ndarray:
        if spacing <= 0:
            raise PcsError("Station spacing must be positive")
        s = np.arange(0, self.length, spacing)
        s = np.r_[s, self.length]
        if include_vertices:
            s = np.unique(np.round(np.r_[s, self.cum], 9))
        return s


def profile(tin: TIN, al: Alignment, step: float):
    s = al.stations(step, include_vertices=True)
    x, y, _, _ = al.locate(s)
    z = tin.z_at(x, y)
    return {"station": (s + al.s0).tolist(), "x": x.tolist(), "y": y.tolist(),
            "z": [None if not np.isfinite(v) else float(v) for v in z],
            "length": al.length, "coverage_pct": float(np.isfinite(z).mean() * 100)}


def cross_section(tin: TIN, al: Alignment, s: float, left: float, right: float, step: float):
    x, y, tx, ty = al.locate(np.array([s]))
    nx_, ny_ = -ty[0], tx[0]                      # left-hand normal
    off = np.arange(-left, right + 1e-9, step)
    off = np.unique(np.r_[off, -left, right])
    z = tin.z_at(x[0] + off * nx_, y[0] + off * ny_)
    return off, z


def area_between(off: np.ndarray, zex: np.ndarray, zdes: np.ndarray):
    """Exact (piecewise-linear) areas of existing-above-design (cut) and below (fill)."""
    ok = np.isfinite(zex) & np.isfinite(zdes)
    d = np.where(ok, zex - zdes, np.nan)
    d0, d1 = d[:-1], d[1:]
    dx = np.diff(off)
    seg = np.isfinite(d0) & np.isfinite(d1)
    cut = fill = 0.0
    both_pos = seg & (d0 >= 0) & (d1 >= 0)
    both_neg = seg & (d0 <= 0) & (d1 <= 0)
    cut += float(((d0 + d1) / 2 * dx)[both_pos].sum())
    fill += float((-(d0 + d1) / 2 * dx)[both_neg].sum())
    cross = seg & ~both_pos & ~both_neg
    if cross.any():
        a, b, w = d0[cross], d1[cross], dx[cross]
        t = a / (a - b)                      # zero crossing fraction
        first, second = a * t * w / 2, b * (1 - t) * w / 2
        cut += float(np.where(a > 0, first, second).sum())
        fill += float(np.where(a > 0, -second, -first).sum())
    return cut, fill, float(seg.mean() * 100) if len(seg) else 0.0


def _daylight(off, zex, edge_off, edge_z, side, cut_slope, fill_slope):
    """Find the catch point on one side. side=+1 right, -1 left. Returns (offset, z) or None."""
    sel = (off * side) >= (edge_off * side) - 1e-9
    o = off[sel] * side
    e = zex[sel]
    if side < 0:                      # walk outward from the edge: nearest to farthest
        o, e = o[::-1], e[::-1]
    if len(o) < 2 or not np.isfinite(e[0]):
        return None
    if abs(e[0] - edge_z) < 1e-9:          # ground meets the design edge exactly
        return float(edge_off), float(edge_z)
    o_rel = o - edge_off * side
    ground_above = e[0] > edge_z
    line = edge_z + o_rel / cut_slope if ground_above else edge_z - o_rel / fill_slope
    f = e - line
    valid = np.isfinite(f)
    for i in range(1, len(f)):
        if not (valid[i] and valid[i - 1]):
            continue
        crossed = (f[i - 1] > 0 and f[i] <= 0) if ground_above else (f[i - 1] < 0 and f[i] >= 0)
        if crossed:
            t = f[i - 1] / (f[i - 1] - f[i])
            oo = o[i - 1] + t * (o[i] - o[i - 1])
            zz = (edge_z + (oo - edge_off * side) / cut_slope) if ground_above else (edge_z - (oo - edge_off * side) / fill_slope)
            return float(oo * side), float(zz)
    return None


def design_sections(tin: TIN, al: Alignment, spacing: float, vertical, template: dict,
                    step: float = 0.25, max_extent: float = 60.0, shrink: float = 1.0):
    """Cut/fill sections along an alignment.

    vertical: [[station, elevation], ...] PVIs, straight grades between them (stations in project chainage).
    template: half_width_left, half_width_right, crossfall_left, crossfall_right (slope, negative = falls
              away from the centreline), cut_slope, fill_slope (H per 1 V).
    """
    pv = np.asarray(vertical, float)
    if pv.ndim != 2 or pv.shape[1] != 2 or len(pv) < 2:
        raise PcsError("Vertical profile needs at least 2 [station, elevation] points")
    pv = pv[np.argsort(pv[:, 0])]
    wl = float(template.get("half_width_left", 5.0))
    wr = float(template.get("half_width_right", wl))
    cl = float(template.get("crossfall_left", -0.02))
    cr = float(template.get("crossfall_right", -0.02))
    cs = float(template.get("cut_slope", 2.0))
    fs = float(template.get("fill_slope", 2.0))
    if min(wl, wr) <= 0 or cs <= 0 or fs <= 0:
        raise PcsError("Template widths and slopes must be positive")
    st = al.stations(spacing, include_vertices=True)
    rows = []
    for s in st:
        sp = s + al.s0
        if sp < pv[0, 0] - 1e-9 or sp > pv[-1, 0] + 1e-9:
            rows.append({"station": float(sp), "status": "outside vertical profile"})
            continue
        zc = float(np.interp(sp, pv[:, 0], pv[:, 1]))
        ze_edge_l, ze_edge_r = zc + cl * wl, zc + cr * wr
        o, z_ex = cross_section(tin, al, s, wl + max_extent, wr + max_extent, step)
        catch_l = _daylight(o, z_ex, -wl, ze_edge_l, -1, cs, fs)
        catch_r = _daylight(o, z_ex, wr, ze_edge_r, +1, cs, fs)
        status = "ok"
        if catch_l is None or catch_r is None:
            status = "no catch point within extent"
        ol = catch_l[0] if catch_l else -(wl + max_extent)
        orr = catch_r[0] if catch_r else (wr + max_extent)
        zl = catch_l[1] if catch_l else ze_edge_l  # unused when missing
        zr = catch_r[1] if catch_r else ze_edge_r
        poly_o = np.array([ol, -wl, 0.0, wr, orr])
        poly_z = np.array([zl, ze_edge_l, zc, ze_edge_r, zr])
        sel = (o >= ol) & (o <= orr)
        oo = np.unique(np.r_[o[sel], poly_o])
        oo = oo[(oo >= ol - 1e-9) & (oo <= orr + 1e-9)]
        if catch_l is None or catch_r is None:
            # no closed section: the area is undefined; flag and skip areas
            rows.append({"station": float(sp), "status": status, "cut_area": None, "fill_area": None,
                         "design_z": zc, "x": float(al.locate(np.array([s]))[0][0]), "y": float(al.locate(np.array([s]))[1][0])})
            continue
        z_des = np.interp(oo, poly_o, poly_z)
        z_exo = np.interp(oo, o, z_ex) if np.isfinite(z_ex).all() else _interp_nan(oo, o, z_ex)
        cut, fill, cov = area_between(oo, z_exo, z_des)
        xx, yy, _, _ = al.locate(np.array([s]))
        rows.append({"station": float(sp), "status": status, "cut_area": cut, "fill_area": fill, "design_z": zc,
                     "catch_left": [ol, zl], "catch_right": [orr, zr], "coverage_pct": cov,
                     "geometry": {"offset": np.round(oo, 3).tolist(),
                                  "existing": [None if not np.isfinite(v) else round(float(v), 3) for v in z_exo],
                                  "design": np.round(z_des, 3).tolist()},
                     "x": float(xx[0]), "y": float(yy[0])})
    # volumes: average end area between consecutive complete sections
    tot_cut = tot_fill = 0.0
    mass = 0.0
    out_rows = []
    prev = None
    skipped = 0
    for r in rows:
        v_cut = v_fill = 0.0
        if r.get("cut_area") is not None and prev is not None:
            ds = r["station"] - prev["station"]
            v_cut = (prev["cut_area"] + r["cut_area"]) / 2 * ds
            v_fill = (prev["fill_area"] + r["fill_area"]) / 2 * ds
            mass += v_cut - v_fill * shrink
            tot_cut += v_cut
            tot_fill += v_fill
        elif r.get("cut_area") is None:
            skipped += 1
        r["interval_cut"], r["interval_fill"], r["mass_ordinate"] = v_cut, v_fill, mass
        out_rows.append(r)
        prev = r if r.get("cut_area") is not None else None
    warnings = []
    if skipped:
        warnings.append(f"{skipped} station(s) had no valid section (outside the surface, outside the vertical profile, or no catch point); "
                        "the volume between them and their neighbours is not counted.")
    return {
        "method": "average end area between stations; design = vertical profile + template + daylight side slopes",
        "total_cut": tot_cut, "total_fill": tot_fill, "net_cut_minus_fill": tot_cut - tot_fill,
        "shrink_factor_applied_to_fill": shrink, "sections": out_rows, "warnings": warnings,
        "length": al.length,
    }


def _interp_nan(xq, x, y):
    ok = np.isfinite(y)
    out = np.full(len(xq), np.nan)
    if ok.sum() < 2:
        return out
    out = np.interp(xq, x[ok], y[ok])
    # blank out queries that fall within NaN gaps
    idx = np.searchsorted(x, xq).clip(1, len(x) - 1)
    bad = ~(ok[idx] & ok[idx - 1])
    out[bad] = np.nan
    return out
