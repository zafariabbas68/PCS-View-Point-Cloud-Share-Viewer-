#!/usr/bin/env python3
"""Compare PCS-View's volume with a reference volume you trust (e.g. a surveyed or vendor-software result).

Example:
  python scripts/validate_volume.py pile.las --polygon boundary.csv --base plane --reference 1534.2 --tolerance-pct 2
  python scripts/validate_volume.py site.las --base-elevation 101.5 --reference 88210 --tolerance-pct 1

boundary.csv: two columns x,y (one vertex per line, optional header). Exit code 0 = within tolerance.
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pcsview.io import load_any  # noqa: E402
from pcsview.surface import TIN, auto_cell, grid_reduce  # noqa: E402
from pcsview.volume import stockpile_volume  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cloud"); ap.add_argument("--polygon"); ap.add_argument("--base", default=None, choices=["plane", "triangulated", "lowest", "elevation"])
    ap.add_argument("--base-elevation", type=float); ap.add_argument("--cell", type=float)
    ap.add_argument("--reference", type=float, required=True, help="reference volume (cubic units)")
    ap.add_argument("--tolerance-pct", type=float, default=2.0)
    a = ap.parse_args()
    cloud, info = load_any(a.cloud)
    xyz = cloud.xyz
    cell = a.cell or auto_cell(xyz, 1_500_000)
    tin = TIN.build(grid_reduce(xyz, cell, "mean") if len(xyz) > 1_500_000 or a.cell else xyz)
    poly = None
    if a.polygon:
        poly = np.loadtxt(a.polygon, delimiter=",", ndmin=2, comments="#", skiprows=0 if _numeric(a.polygon) else 1)[:, :2].tolist()
    base = {"type": a.base or ("elevation" if a.base_elevation is not None else ("plane" if poly else "elevation"))}
    if a.base_elevation is not None:
        base = {"type": "elevation", "value": a.base_elevation}
    r = stockpile_volume(tin, poly, base)
    v = r["volume_above_base"]
    diff = v - a.reference
    pct = 100 * diff / a.reference
    print(f"PCS-View volume : {v:,.3f}\nReference       : {a.reference:,.3f}\nDifference      : {diff:+,.3f}  ({pct:+.2f} %)\nTolerance       : +/- {a.tolerance_pct} %")
    if r.get("volume_uncertainty_estimate"):
        print(f"Est. uncertainty: +/- {r['volume_uncertainty_estimate']:,.1f}")
    for w in r["warnings"]:
        print("WARNING:", w)
    ok = abs(pct) <= a.tolerance_pct
    print("RESULT:", "WITHIN TOLERANCE" if ok else "OUTSIDE TOLERANCE")
    return 0 if ok else 1


def _numeric(path):
    try:
        float(open(path).readline().split(",")[0]); return True
    except ValueError:
        return False


if __name__ == "__main__":
    sys.exit(main())
