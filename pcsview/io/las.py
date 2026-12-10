"""LAS 1.0-1.4 reader/writer (uncompressed). LAZ is read through optional `laspy`.

Layout follows the ASPRS LAS specification. Coordinates are reconstructed in
float64 as  int32 * scale + offset  so no precision is lost.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np

from ..cloud import PointCloud
from ..errors import PcsError

# Point data record length for each Point Data Record Format (without extra bytes)
PDRF_LEN = {0: 20, 1: 28, 2: 26, 3: 34, 4: 57, 5: 63, 6: 30, 7: 36, 8: 38, 9: 59, 10: 67}
RGB_OFFSET = {2: 20, 3: 28, 5: 28, 7: 30, 8: 30, 10: 30}
_CHUNK = 2_000_000


def _parse_vlrs(f, header_size: int, n_vlr: int) -> dict:
    """Extract CRS hints (EPSG code / WKT) from the Variable Length Records."""
    out = {}
    f.seek(header_size)
    for _ in range(n_vlr):
        raw = f.read(54)
        if len(raw) < 54:
            break
        _, user, rec_id, length = struct.unpack("<H16sHH", raw[:22])
        body = f.read(length)
        user = user.split(b"\0")[0].decode("ascii", "ignore")
        if user == "LASF_Projection" and rec_id == 2112 and body:
            out["wkt"] = body.split(b"\0")[0].decode("utf-8", "ignore")
            m = re.findall(r'AUTHORITY\["EPSG","(\d+)"\]\s*\]\s*$', out["wkt"].strip())
            if m:
                out["epsg"] = int(m[-1])
        elif user == "LASF_Projection" and rec_id == 34735 and len(body) >= 8:
            nkeys = struct.unpack("<H", body[6:8])[0]
            for i in range(nkeys):
                o = 8 + 8 * i
                if o + 8 > len(body):
                    break
                key, loc, _cnt, val = struct.unpack("<HHHH", body[o:o + 8])
                if key in (3072, 2048) and loc == 0 and val not in (0, 32767):
                    out.setdefault("epsg", val)
    return out


def read_las(path, max_points: int | None = None):
    """Return (PointCloud, info). Decimates by stride if above max_points."""
    path = Path(path)
    with open(path, "rb") as f:
        hdr = f.read(375)
        if len(hdr) < 227 or hdr[:4] != b"LASF":
            raise PcsError("Not a valid LAS file (missing LASF signature)")
        major, minor = hdr[24], hdr[25]
        header_size = struct.unpack("<H", hdr[94:96])[0]
        data_offset = struct.unpack("<I", hdr[96:100])[0]
        n_vlr = struct.unpack("<I", hdr[100:104])[0]
        pdrf_raw = hdr[104]
        pdrf = pdrf_raw & 0x3F
        compressed = bool(pdrf_raw & 0x80)
        rec_len = struct.unpack("<H", hdr[105:107])[0]
        n = struct.unpack("<I", hdr[107:111])[0]
        if minor >= 4 and len(hdr) >= 255:
            n64 = struct.unpack("<Q", hdr[247:255])[0]
            if n64:
                n = n64
        scale = np.array(struct.unpack("<3d", hdr[131:155]))
        offset = np.array(struct.unpack("<3d", hdr[155:179]))
        vlr = _parse_vlrs(f, header_size, n_vlr)

    if compressed:
        return _read_laz(path, max_points)
    if major != 1 or pdrf not in PDRF_LEN:
        raise PcsError(f"Unsupported LAS version {major}.{minor} / point format {pdrf}")
    if rec_len < PDRF_LEN[pdrf]:
        raise PcsError("Corrupt LAS header: point record length too small")
    if np.any(scale == 0) or not np.all(np.isfinite(scale)):
        raise PcsError("Corrupt LAS header: invalid scale factors")

    warnings = []
    size = path.stat().st_size
    avail = (size - data_offset) // rec_len
    if n == 0 and avail > 0:
        n = avail
    if avail < n:
        warnings.append(f"File is truncated: header declares {n} points, only {avail} present")
        n = avail
    if n == 0:
        raise PcsError("LAS file contains no points")

    cls_off = 16 if pdrf >= 6 else 15
    names = ["x", "y", "z", "intensity", "cls"]
    formats = ["<i4", "<i4", "<i4", "<u2", "u1"]
    offsets = [0, 4, 8, 12, cls_off]
    if pdrf in RGB_OFFSET:
        o = RGB_OFFSET[pdrf]
        names += ["r", "g", "b"]
        formats += ["<u2"] * 3
        offsets += [o, o + 2, o + 4]
    dt = np.dtype({"names": names, "formats": formats, "offsets": offsets, "itemsize": rec_len})
    mm = np.memmap(path, dtype=dt, mode="r", offset=data_offset, shape=(n,))

    stride = 1
    if max_points and n > max_points:
        stride = int(np.ceil(n / max_points))
        warnings.append(f"Decimated: kept every {stride}th point ({n} -> {len(range(0, n, stride))})")
    sel = slice(0, n, stride)
    m = len(range(0, n, stride))
    xyz = np.empty((m, 3))
    inten = np.empty(m, np.uint16)
    cls = np.empty(m, np.uint8)
    rgb = np.empty((m, 3), np.uint16) if pdrf in RGB_OFFSET else None
    step = _CHUNK
    for a in range(0, m, step):
        b = min(m, a + step)
        # indices a..b in the decimated sequence map to a*stride..
        rows = mm[sel][a:b]
        xyz[a:b, 0] = rows["x"] * scale[0] + offset[0]
        xyz[a:b, 1] = rows["y"] * scale[1] + offset[1]
        xyz[a:b, 2] = rows["z"] * scale[2] + offset[2]
        inten[a:b] = rows["intensity"]
        c = rows["cls"]
        cls[a:b] = (c & 0x1F) if pdrf < 6 else c
        if rgb is not None:
            rgb[a:b, 0], rgb[a:b, 1], rgb[a:b, 2] = rows["r"], rows["g"], rows["b"]
    del mm

    rgb8 = None
    if rgb is not None:
        if rgb.max() > 255:
            rgb = rgb >> 8
        if rgb.max() > 0:
            rgb8 = rgb.astype(np.uint8)
    info = {
        "format": "LAS", "version": f"{major}.{minor}", "point_format": pdrf,
        "declared_points": int(n), "warnings": warnings, **vlr,
    }
    return PointCloud(xyz, rgb8, inten, cls), info


def _read_laz(path: Path, max_points):
    try:
        import laspy  # type: ignore
    except ImportError:
        raise PcsError(
            "LAZ (compressed LAS) needs the optional 'laspy[lazrs]' package. "
            "Install it (pip install 'laspy[lazrs]') or convert the file to LAS first."
        )
    las = laspy.read(str(path))
    n = len(las.x)
    stride = int(np.ceil(n / max_points)) if max_points and n > max_points else 1
    sel = slice(0, n, stride)
    xyz = np.column_stack([np.asarray(las.x)[sel], np.asarray(las.y)[sel], np.asarray(las.z)[sel]])
    dims = set(las.point_format.dimension_names)
    rgb = None
    if {"red", "green", "blue"} <= dims:
        rgb = np.column_stack([np.asarray(las.red)[sel], np.asarray(las.green)[sel], np.asarray(las.blue)[sel]])
        rgb = (rgb >> 8 if rgb.max() > 255 else rgb).astype(np.uint8)
        if rgb.max() == 0:
            rgb = None
    inten = np.asarray(las.intensity)[sel].astype(np.uint16) if "intensity" in dims else None
    cls = np.asarray(las.classification)[sel].astype(np.uint8) if "classification" in dims else None
    warnings = [f"Decimated: kept every {stride}th point"] if stride > 1 else []
    info = {"format": "LAZ", "version": f"{las.header.version.major}.{las.header.version.minor}",
            "point_format": las.header.point_format.id, "declared_points": int(n), "warnings": warnings}
    return PointCloud(xyz, rgb, inten, cls), info


def write_las(path, cloud: PointCloud, scale: float = 0.001) -> None:
    """Write LAS 1.2 (format 3 with colour, otherwise format 1-less format 0)."""
    n = len(cloud)
    if n == 0:
        raise PcsError("Nothing to write")
    mn, mx = cloud.bounds()
    offset = np.floor(mn)
    while np.any((mx - offset) / scale > 2.0e9):
        scale *= 10
    has_rgb = cloud.rgb is not None
    pdrf = 3 if has_rgb else 0
    rec_len = PDRF_LEN[pdrf]
    dt_fields = [("x", "<i4"), ("y", "<i4"), ("z", "<i4"), ("intensity", "<u2"), ("flags", "u1"),
                 ("cls", "u1"), ("angle", "i1"), ("user", "u1"), ("src", "<u2")]
    if has_rgb:
        dt_fields += [("gps", "<f8"), ("r", "<u2"), ("g", "<u2"), ("b", "<u2")]
    dt = np.dtype(dt_fields)
    assert dt.itemsize == rec_len, (dt.itemsize, rec_len)
    header = struct.pack(
        "<4sHHIHH8sBB32s32sHHHIIBHI5I3d3d6d",
        b"LASF", 0, 0, 0, 0, 0, b"\0" * 8, 1, 2,
        b"PCS-View".ljust(32, b"\0"), b"PCS-View".ljust(32, b"\0"), 1, 2026, 227, 227, 0, pdrf, rec_len, n,
        n, 0, 0, 0, 0, scale, scale, scale, offset[0], offset[1], offset[2],
        mx[0], mn[0], mx[1], mn[1], mx[2], mn[2],
    )
    assert len(header) == 227
    with open(path, "wb") as f:
        f.write(header)
        for a in range(0, n, _CHUNK):
            b = min(n, a + _CHUNK)
            rec = np.zeros(b - a, dt)
            q = np.rint((cloud.xyz[a:b] - offset) / scale)
            rec["x"], rec["y"], rec["z"] = q[:, 0], q[:, 1], q[:, 2]
            rec["flags"] = 0x11  # return 1 of 1
            if cloud.intensity is not None:
                rec["intensity"] = cloud.intensity[a:b]
            if cloud.classification is not None:
                rec["cls"] = cloud.classification[a:b] & 0x1F
            if has_rgb:
                rec["r"], rec["g"], rec["b"] = (cloud.rgb[a:b].astype(np.uint16) * 257).T
            f.write(rec.tobytes())
