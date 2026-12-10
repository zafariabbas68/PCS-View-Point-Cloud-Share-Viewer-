"""Delimited text readers (XYZ / CSV / TXT / PTS / ASC)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..cloud import PointCloud
from ..errors import PcsError

_X = {"x", "easting", "east", "e"}
_Y = {"y", "northing", "north", "n"}
_Z = {"z", "elevation", "height", "elev", "h"}
_R = {"r", "red"}
_G = {"g", "green"}
_B = {"b", "blue"}
_I = {"i", "intensity"}
_C = {"class", "classification"}


def _is_num(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def read_table(path, skip: int = 0, nrows: int | None = None, delim=None) -> np.ndarray:
    """Parse numbers fast with pandas when available, else numpy."""
    try:
        import pandas as pd  # type: ignore
        df = pd.read_csv(path, sep=delim if delim else r"\s+", header=None, skiprows=skip, nrows=nrows,
                         comment="#", dtype=np.float64, engine="c" if delim else "python",
                         on_bad_lines="skip")
        return df.to_numpy()
    except ImportError:
        return np.loadtxt(path, delimiter=delim, skiprows=skip, max_rows=nrows, comments="#", ndmin=2)


def read_text(path, max_points: int | None = None):
    path = Path(path)
    with open(path, "r", errors="ignore") as f:
        head = [ln for ln in (f.readline() for _ in range(6)) if ln.strip()]
    if not head:
        raise PcsError("File is empty")
    first = head[0].strip()
    delim = next((d for d in (",", ";", "\t") if d in first), None)
    toks = [t.strip().strip('"') for t in (first.split(delim) if delim else first.split())]
    skip, names = 0, None
    warnings = []
    if len(toks) == 1 and toks[0].isdigit() and len(head) > 1:  # PTS: first line = point count
        skip = 1
        toks = [t.strip() for t in (head[1].split(delim) if delim else head[1].split())]
    elif not all(_is_num(t) for t in toks):
        names = [t.lower() for t in toks]
        skip = 1
    try:
        data = read_table(path, skip=skip, delim=delim)
    except Exception as e:  # noqa: BLE001
        raise PcsError(f"Could not parse numeric columns: {e}")
    if data.ndim != 2 or data.shape[1] < 3:
        raise PcsError("Text point files need at least 3 numeric columns (X Y Z)")
    ncol = data.shape[1]

    ix = iy = iz = ir = ig = ib = ii = ic = None
    if names:
        def find(s):
            return next((k for k, nm in enumerate(names) if nm in s), None)
        ix, iy, iz = find(_X), find(_Y), find(_Z)
        ir, ig, ib, ii, ic = find(_R), find(_G), find(_B), find(_I), find(_C)
        if None in (ix, iy, iz):
            ix, iy, iz = 0, 1, 2
            warnings.append("Header names not recognised; using first three columns as X Y Z")
    else:
        ix, iy, iz = 0, 1, 2
        if ncol == 4:
            ii = 3
        elif ncol >= 6:
            blk = data[:1000, 3:6]
            if np.all(blk == np.rint(blk)) and blk.min() >= 0 and blk.max() <= 255:
                ir, ig, ib = 3, 4, 5
            elif ncol >= 7:
                blk = data[:1000, 4:7]
                if np.all(blk == np.rint(blk)) and blk.min() >= 0 and blk.max() <= 255:
                    ii, ir, ig, ib = 3, 4, 5, 6
    xyz = data[:, [ix, iy, iz]]
    ok = np.isfinite(xyz).all(axis=1)
    if not ok.all():
        warnings.append(f"Dropped {int((~ok).sum())} rows with non-finite coordinates")
    data, xyz = data[ok], xyz[ok]
    if max_points and len(xyz) > max_points:
        s = int(np.ceil(len(xyz) / max_points))
        data, xyz = data[::s], xyz[::s]
        warnings.append(f"Decimated: kept every {s}th point")
    rgb = None
    if None not in (ir, ig, ib):
        rgb = np.clip(data[:, [ir, ig, ib]], 0, 255).astype(np.uint8)
    inten = None
    if ii is not None:
        v = data[:, ii]
        inten = np.clip(v, 0, 65535).astype(np.uint16)
    cls = np.clip(data[:, ic], 0, 255).astype(np.uint8) if ic is not None else None
    info = {"format": "TEXT", "columns": int(ncol), "header": bool(names), "warnings": warnings}
    return PointCloud(xyz, rgb, inten, cls), info
