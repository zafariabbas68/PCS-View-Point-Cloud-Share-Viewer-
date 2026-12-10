"""Point cloud file input/output."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..cloud import PointCloud
from ..errors import PcsError
from .las import read_las, write_las
from .ply import read_ply, write_ply
from .text import read_text

READERS = {
    ".las": read_las, ".laz": read_las, ".ply": read_ply,
    ".xyz": read_text, ".txt": read_text, ".csv": read_text, ".pts": read_text, ".asc": read_text,
}
SUPPORTED = sorted(READERS)

_PROPRIETARY = {
    ".rwcx": "Trimble RealWorks", ".rwi": "Trimble RealWorks", ".rwp": "Trimble RealWorks",
    ".e57": "E57", ".fls": "FARO", ".rcp": "Autodesk ReCap", ".rcs": "Autodesk ReCap",
    ".dmt": "Trimble", ".db1": "Trimble",
}


def load_any(path, ext: str | None = None, max_points: int | None = None):
    path = Path(path)
    ext = (ext or path.suffix).lower()
    if ext in _PROPRIETARY:
        raise PcsError(
            f"{ext} is a proprietary/binary format ({_PROPRIETARY[ext]}) that cannot be read reliably "
            f"without the vendor SDK. Export the scan as LAS, LAZ or PLY from the originating software "
            f"and upload that file instead. Supported: {', '.join(SUPPORTED)}.",
            "unsupported_format", 415)
    reader = READERS.get(ext)
    if reader is None:
        raise PcsError(f"Unsupported file type '{ext}'. Supported: {', '.join(SUPPORTED)}",
                       "unsupported_format", 415)
    cloud, info = reader(path, max_points)
    ok = np.isfinite(cloud.xyz).all(axis=1)
    if not ok.all():
        info.setdefault("warnings", []).append(f"Removed {int((~ok).sum())} non-finite points")
        cloud = cloud.subset(ok)
    if len(cloud) < 3:
        raise PcsError("File contains fewer than 3 valid points")
    # fields that exist in the format but carry no information (all zero) are dropped
    if cloud.classification is not None and not cloud.classification.any():
        cloud.classification = None
    if cloud.intensity is not None and not cloud.intensity.any():
        cloud.intensity = None
    return cloud, info
