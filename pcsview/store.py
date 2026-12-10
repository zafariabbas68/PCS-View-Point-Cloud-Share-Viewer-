"""On-disk dataset and result storage."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .cloud import PointCloud
from .errors import NotFound, PcsError

_ID = re.compile(r"^[0-9a-f]{32}$")
UNITS = {"m", "ft", "us-ft"}


def check_id(i: str) -> str:
    if not isinstance(i, str) or not _ID.match(i):
        raise NotFound("Unknown identifier")
    return i


def sha256_file(path: Path, bufsize: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(bufsize):
            h.update(chunk)
    return h.hexdigest()


class Store:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.ds_dir = self.root / "datasets"
        self.res_dir = self.root / "results"
        self.tmp_dir = self.root / "tmp"
        for d in (self.ds_dir, self.res_dir, self.tmp_dir):
            d.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # -- datasets -------------------------------------------------------------
    def _meta_path(self, i: str) -> Path:
        return self.ds_dir / check_id(i) / "meta.json"

    def create(self, cloud: PointCloud, name: str, filename: str, sha256: str, info: dict, unit: str = "m") -> dict:
        i = uuid.uuid4().hex
        d = self.ds_dir / i
        cloud.save(d / "points")
        mn, mx = cloud.bounds()
        meta = {
            "id": i, "name": name, "filename": filename, "sha256": sha256,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "point_count": len(cloud), "bounds_min": mn.tolist(), "bounds_max": mx.tolist(),
            "has_rgb": cloud.rgb is not None, "has_intensity": cloud.intensity is not None,
            "has_classification": cloud.classification is not None,
            "unit": unit if unit in UNITS else "m", "crs": (f"EPSG:{info['epsg']}" if info.get("epsg") else None),
            "source_info": {k: v for k, v in info.items() if k != "wkt"},
            "warnings": info.get("warnings", []), "revision": 0,
        }
        self._write_meta(i, meta)
        return meta

    def _write_meta(self, i: str, meta: dict) -> None:
        p = self._meta_path(i)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, indent=1))
        tmp.replace(p)

    def meta(self, i: str) -> dict:
        p = self._meta_path(i)
        if not p.exists():
            raise NotFound("Dataset not found")
        return json.loads(p.read_text())

    def update_meta(self, i: str, **changes) -> dict:
        with self._lock:
            m = self.meta(i)
            m.update(changes)
            self._write_meta(i, m)
            return m

    def list(self) -> list:
        out = []
        for d in sorted(self.ds_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if (d / "meta.json").exists():
                try:
                    out.append(json.loads((d / "meta.json").read_text()))
                except json.JSONDecodeError:
                    continue
        return out

    def load(self, i: str, mmap: bool = False) -> PointCloud:
        self.meta(i)
        return PointCloud.load(self.ds_dir / i / "points", mmap=mmap)

    def set_classification(self, i: str, classification) -> dict:
        with self._lock:
            c = self.load(i)
            m0 = self.meta(i)
            ref = self.ds_dir / i / "points" / "ref_class.npy"
            if c.classification is not None and not m0.get("reference_saved") and not ref.exists():
                np.save(ref, np.asarray(c.classification), allow_pickle=False)     # keep the file's own classes once
                m0["reference_saved"] = True
                self._write_meta(i, m0)
            c.classification = classification
            c.save(self.ds_dir / i / "points")
            m = self.meta(i)
            m["has_classification"] = True
            m["revision"] = int(m.get("revision", 0)) + 1
            self._write_meta(i, m)
            return m

    def reference_classification(self, i: str):
        """The classes that came with the file, kept the first time they were overwritten (or None)."""
        self.meta(i)
        p = self.ds_dir / i / "points" / "ref_class.npy"
        return np.load(p, allow_pickle=False) if p.exists() else None

    def delete(self, i: str) -> None:
        self.meta(i)
        shutil.rmtree(self.ds_dir / i)
        shutil.rmtree(self.res_dir / i, ignore_errors=True)

    # -- results (audit trail) ----------------------------------------------------
    def save_result(self, ds_id: str, kind: str, params: dict, result: dict) -> str:
        rid = uuid.uuid4().hex
        d = self.res_dir / check_id(ds_id)
        d.mkdir(parents=True, exist_ok=True)
        rec = {"id": rid, "dataset_id": ds_id, "kind": kind, "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "params": params, "result": result, "dataset_revision": self.meta(ds_id).get("revision", 0)}
        (d / f"{rid}.json").write_text(json.dumps(rec))
        return rid

    def result(self, rid: str) -> dict:
        check_id(rid)
        for d in self.res_dir.iterdir():
            p = d / f"{rid}.json"
            if p.exists():
                return json.loads(p.read_text())
        raise NotFound("Result not found")

    def results_for(self, ds_id: str) -> list:
        d = self.res_dir / check_id(ds_id)
        if not d.exists():
            return []
        out = []
        for p in sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            r = json.loads(p.read_text())
            out.append({k: r[k] for k in ("id", "kind", "created", "params")})
        return out
