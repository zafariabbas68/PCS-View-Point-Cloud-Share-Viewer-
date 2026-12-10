"""Self-contained HTML calculation report (audit trail)."""
from __future__ import annotations

import html
from datetime import datetime, timezone

from . import __version__

_NUM_SKIP = {"preview", "sections", "z_histogram", "profile"}


def _fmt(v):
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".") if abs(v) < 1e15 else str(v)
    if isinstance(v, (list, tuple)):
        if len(v) <= 6 and all(not isinstance(x, (list, dict)) for x in v):
            return ", ".join(_fmt(x) for x in v)
        return f"[{len(v)} items]"
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_fmt(x)}" for k, x in v.items())
    return "" if v is None else str(v)


def _table(d: dict, skip=()):
    rows = "".join(f"<tr><th>{html.escape(str(k).replace('_', ' '))}</th><td>{html.escape(_fmt(v))}</td></tr>"
                   for k, v in d.items() if k not in skip and k not in _NUM_SKIP and k != "warnings")
    return f"<table>{rows}</table>"


def render_report(title: str, dataset: dict, kind: str, params: dict, result: dict, created: str | None = None) -> str:
    created = created or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    unit = dataset.get("unit", "m")
    warns = result.get("warnings") or []
    w = "".join(f"<li>{html.escape(x)}</li>" for x in warns) or "<li>None.</li>"
    ds = {"name": dataset.get("name"), "original file": dataset.get("filename"), "SHA-256": dataset.get("sha256"),
          "points": dataset.get("point_count"), "CRS": dataset.get("crs") or "not set", "units": unit,
          "bounds min": dataset.get("bounds_min"), "bounds max": dataset.get("bounds_max"),
          "classification revision": dataset.get("revision", 0)}
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font:14px/1.5 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#111}}
h1{{font-size:1.5rem}}h2{{font-size:1.05rem;margin-top:1.8rem;border-bottom:1px solid #ccc;padding-bottom:.2rem}}
table{{border-collapse:collapse;width:100%}}th,td{{text-align:left;padding:.3rem .6rem;border-bottom:1px solid #eee;vertical-align:top}}
th{{width:38%;font-weight:600;color:#444;text-transform:capitalize}}.warn{{background:#fff7e0;border:1px solid #f0d37a;padding:.5rem 1rem}}
.small{{color:#666;font-size:12px}}</style></head><body>
<h1>{html.escape(title)}</h1>
<p class="small">Generated {created} by PCS-View {__version__}. Calculation type: <b>{html.escape(kind)}</b>. Linear unit: {html.escape(unit)}.</p>
<h2>Warnings and data-quality notes</h2><div class="warn"><ul>{w}</ul></div>
<h2>Results</h2>{_table(result)}
<h2>Parameters</h2>{_table(params)}
<h2>Input dataset</h2>{_table(ds)}
<h2>Method and conventions</h2>
<p>{html.escape(str(result.get("method", "")))}</p>
<p class="small">Sign convention: cut = existing ground above the reference (material removed), fill = existing ground below the reference
(material added), net = cut - fill. Volumes are in cubic {html.escape(unit)}.</p>
<p class="small">This report documents an automated calculation. Results depend on the quality and coverage of the input point cloud and must be
reviewed by a qualified surveyor or engineer before being used for payment, design or legal purposes.</p>
</body></html>"""
