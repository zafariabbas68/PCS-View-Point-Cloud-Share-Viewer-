"""PointCloud container. Coordinates are float64 and absolute (never float32)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from .errors import PcsError


@dataclass
class PointCloud:
    xyz: np.ndarray                              # (N,3) float64, absolute coordinates
    rgb: Optional[np.ndarray] = None             # (N,3) uint8
    intensity: Optional[np.ndarray] = None       # (N,) uint16
    classification: Optional[np.ndarray] = None  # (N,) uint8, ASPRS codes

    def __post_init__(self):
        self.xyz = np.ascontiguousarray(self.xyz, dtype=np.float64)
        if self.xyz.ndim != 2 or self.xyz.shape[1] != 3:
            raise PcsError("Point array must have shape (N, 3)")

    def __len__(self) -> int:
        return len(self.xyz)

    def bounds(self):
        if len(self) == 0:
            raise PcsError("Point cloud is empty")
        return self.xyz.min(axis=0), self.xyz.max(axis=0)

    def subset(self, sel) -> "PointCloud":
        return PointCloud(
            self.xyz[sel],
            None if self.rgb is None else self.rgb[sel],
            None if self.intensity is None else self.intensity[sel],
            None if self.classification is None else self.classification[sel],
        )

    _FIELDS = ("xyz", "rgb", "intensity", "classification")

    def save(self, directory: Path) -> None:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        for name in self._FIELDS:
            arr = getattr(self, name)
            path = directory / f"{name}.npy"
            if arr is None:
                path.unlink(missing_ok=True)
            else:
                tmp = directory / f"{name}.tmp.npy"
                np.save(tmp, arr, allow_pickle=False)
                tmp.replace(path)

    @classmethod
    def load(cls, directory: Path, mmap: bool = False) -> "PointCloud":
        directory = Path(directory)
        mode = "r" if mmap else None
        kw = {}
        for name in cls._FIELDS:
            p = directory / f"{name}.npy"
            kw[name] = np.load(p, mmap_mode=mode, allow_pickle=False) if p.exists() else None
        if kw["xyz"] is None:
            raise PcsError("Dataset has no point data", "corrupt", 500)
        return cls(**kw)


def thin_voxel(xyz: np.ndarray, size: float) -> np.ndarray:
    """Indices of one representative point per 3D voxel of the given size."""
    if size <= 0:
        return np.arange(len(xyz))
    mn = xyz.min(axis=0)
    k = np.floor((xyz - mn) / size).astype(np.int64)
    dims = k.max(axis=0) + 1
    key = (k[:, 0] * dims[1] + k[:, 1]) * dims[2] + k[:, 2]
    _, idx = np.unique(key, return_index=True)
    return np.sort(idx)


def thin_to_target(xyz: np.ndarray, target: int) -> np.ndarray:
    """Voxel-thin so roughly `target` points remain (display LOD). Returns indices."""
    n = len(xyz)
    if n <= target:
        return np.arange(n)
    mn, mx = xyz.min(axis=0), xyz.max(axis=0)
    ext = np.maximum(mx - mn, 1e-9)
    # surveys are mostly 2.5D: start from area-based spacing
    size = float(np.sqrt(ext[0] * ext[1] / target))
    if size <= 0:
        size = float(ext.max() / target ** (1 / 3))
    idx = thin_voxel(xyz, size)
    for _ in range(8):
        if len(idx) <= target * 1.15:
            break
        size *= np.sqrt(len(idx) / target)
        idx = thin_voxel(xyz, size)
    if len(idx) > target * 1.5:  # last resort: stride
        idx = idx[:: int(np.ceil(len(idx) / target))]
    return idx
