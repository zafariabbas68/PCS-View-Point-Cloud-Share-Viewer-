"""PLY reader (ascii, binary little/big endian) and binary writer."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..cloud import PointCloud
from ..errors import PcsError
from .text import read_table

_T = {"char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2",
      "ushort": "u2", "uint16": "u2", "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4",
      "float": "f4", "float32": "f4", "double": "f8", "float64": "f8"}


def _header(path):
    with open(path, "rb") as f:
        if f.readline().strip() != b"ply":
            raise PcsError("Not a PLY file")
        fmt, elements, cur = None, [], None
        while True:
            line = f.readline()
            if not line:
                raise PcsError("PLY header is not terminated")
            tok = line.decode("ascii", "ignore").split()
            if not tok:
                continue
            if tok[0] == "format":
                fmt = tok[1]
            elif tok[0] == "element":
                cur = {"name": tok[1], "count": int(tok[2]), "props": []}
                elements.append(cur)
            elif tok[0] == "property" and cur is not None:
                if tok[1] == "list":
                    cur["props"].append(("list", tok[-1]))
                else:
                    cur["props"].append((tok[2], tok[1]))
            elif tok[0] == "end_header":
                return fmt, elements, f.tell()


def read_ply(path, max_points: int | None = None):
    path = Path(path)
    fmt, elements, start = _header(path)
    if not elements or elements[0]["name"] != "vertex":
        raise PcsError("PLY: expected a 'vertex' element first")
    v = elements[0]
    n = v["count"]
    if any(p[0] == "list" for p in v["props"]):
        raise PcsError("PLY: list properties on vertices are not supported")
    names = [p[0] for p in v["props"]]
    if not {"x", "y", "z"} <= set(names):
        raise PcsError("PLY vertex element has no x/y/z")
    warnings = []
    if fmt == "ascii":
        arr = read_table(path, skip=_count_lines(path, start), nrows=n)
        cols = {nm: arr[:, i] for i, nm in enumerate(names) if i < arr.shape[1]}
    elif fmt in ("binary_little_endian", "binary_big_endian"):
        end = "<" if fmt == "binary_little_endian" else ">"
        dt = np.dtype([(nm, end + _T[ty]) for nm, ty in v["props"]])
        avail = (path.stat().st_size - start) // dt.itemsize
        if avail < n:
            warnings.append(f"File is truncated: header declares {n} vertices, only {avail} present")
            n = avail
        arr = np.fromfile(path, dtype=dt, count=n, offset=start)
        cols = {nm: arr[nm] for nm in names}
    else:
        raise PcsError(f"Unsupported PLY format '{fmt}'")
    xyz = np.column_stack([cols["x"], cols["y"], cols["z"]]).astype(np.float64)
    pick = lambda *c: next((cols[k] for k in c if k in cols), None)  # noqa: E731
    r, g, b = pick("red", "r", "diffuse_red"), pick("green", "g", "diffuse_green"), pick("blue", "b", "diffuse_blue")
    rgb = None
    if r is not None and g is not None and b is not None:
        rgb = np.column_stack([r, g, b]).astype(np.float64)
        if rgb.max() <= 1.0:
            rgb = rgb * 255
        rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    inten = pick("intensity", "scalar_intensity")
    inten = None if inten is None else np.clip(inten, 0, 65535).astype(np.uint16)
    cls = pick("classification", "class")
    cls = None if cls is None else np.clip(cls, 0, 255).astype(np.uint8)
    ok = np.isfinite(xyz).all(axis=1)
    if not ok.all():
        warnings.append(f"Dropped {int((~ok).sum())} non-finite vertices")
        xyz, rgb, inten, cls = xyz[ok], _s(rgb, ok), _s(inten, ok), _s(cls, ok)
    if max_points and len(xyz) > max_points:
        s = int(np.ceil(len(xyz) / max_points))
        xyz, rgb, inten, cls = xyz[::s], _s(rgb, slice(None, None, s)), _s(inten, slice(None, None, s)), _s(cls, slice(None, None, s))
        warnings.append(f"Decimated: kept every {s}th point")
    return PointCloud(xyz, rgb, inten, cls), {"format": "PLY", "encoding": fmt, "warnings": warnings}


def _s(a, sel):
    return None if a is None else a[sel]


def _count_lines(path, upto_byte):
    with open(path, "rb") as f:
        return f.read(upto_byte).count(b"\n")


def write_ply(path, cloud: PointCloud) -> None:
    n = len(cloud)
    fields = [("x", "<f8"), ("y", "<f8"), ("z", "<f8")]
    if cloud.rgb is not None:
        fields += [("red", "u1"), ("green", "u1"), ("blue", "u1")]
    if cloud.intensity is not None:
        fields += [("intensity", "<u2")]
    if cloud.classification is not None:
        fields += [("classification", "u1")]
    dt = np.dtype(fields)
    tname = {"<f8": "double", "u1": "uchar", "<u2": "ushort"}
    head = ["ply", "format binary_little_endian 1.0", f"element vertex {n}"]
    head += [f"property {tname[t]} {nm}" for nm, t in fields] + ["end_header"]
    with open(path, "wb") as f:
        f.write(("\n".join(head) + "\n").encode("ascii"))
        for a in range(0, n, 1_000_000):
            b = min(n, a + 1_000_000)
            rec = np.empty(b - a, dt)
            rec["x"], rec["y"], rec["z"] = cloud.xyz[a:b].T
            if cloud.rgb is not None:
                rec["red"], rec["green"], rec["blue"] = cloud.rgb[a:b].T
            if cloud.intensity is not None:
                rec["intensity"] = cloud.intensity[a:b]
            if cloud.classification is not None:
                rec["classification"] = cloud.classification[a:b]
            f.write(rec.tobytes())
