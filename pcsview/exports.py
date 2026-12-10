"""Exporters: CSV, DXF (3D polylines), LandXML TIN surface, GeoJSON."""
from __future__ import annotations

from datetime import datetime, timezone
from xml.sax.saxutils import escape

import numpy as np

from .surface import TIN


def write_csv(path, cloud, chunk: int = 1_000_000) -> None:
    cols = ["X", "Y", "Z"]
    if cloud.rgb is not None:
        cols += ["R", "G", "B"]
    if cloud.intensity is not None:
        cols += ["Intensity"]
    if cloud.classification is not None:
        cols += ["Classification"]
    with open(path, "w", newline="") as f:
        f.write(",".join(cols) + "\n")
        for a in range(0, len(cloud), chunk):
            b = min(len(cloud), a + chunk)
            parts = [cloud.xyz[a:b]]
            fmt = ["%.4f"] * 3
            if cloud.rgb is not None:
                parts.append(cloud.rgb[a:b].astype(np.float64)); fmt += ["%d"] * 3
            if cloud.intensity is not None:
                parts.append(cloud.intensity[a:b, None].astype(np.float64)); fmt += ["%d"]
            if cloud.classification is not None:
                parts.append(cloud.classification[a:b, None].astype(np.float64)); fmt += ["%d"]
            np.savetxt(f, np.hstack(parts), fmt=fmt, delimiter=",")


def contours_dxf(lines, layer_major: str = "CONTOUR_INDEX", layer_minor: str = "CONTOUR") -> str:
    """ASCII DXF (R12 compatible): one 3D POLYLINE per contour at its elevation."""
    o = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "0", "ENDSEC",
         "0", "SECTION", "2", "ENTITIES"]
    for c in lines:
        layer = layer_major if c.get("is_index") else layer_minor
        o += ["0", "POLYLINE", "8", layer, "66", "1", "70", "9" if c["closed"] else "8",
              "10", "0.0", "20", "0.0", "30", "0.0"]
        for x, y in c["points"]:
            o += ["0", "VERTEX", "8", layer, "10", f"{x:.4f}", "20", f"{y:.4f}", "30", f"{c['elevation']:.4f}", "70", "32"]
        o += ["0", "SEQEND", "8", layer]
    o += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(o) + "\n"


def landxml_surface(tin: TIN, name: str = "PCS-View surface", unit: str = "m") -> str:
    """LandXML 1.2 TIN. Point coordinates are written Northing Easting Elevation as the schema requires."""
    v = tin.vertices_abs()
    now = datetime.now(timezone.utc)
    if unit == "m":
        units = '<Metric areaUnit="squareMeter" linearUnit="meter" volumeUnit="cubicMeter" temperatureUnit="celsius" pressureUnit="HPA"/>'
    else:
        units = '<Imperial areaUnit="squareFoot" linearUnit="foot" volumeUnit="cubicFeet" temperatureUnit="fahrenheit" pressureUnit="inHG"/>'
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2" date="{now:%Y-%m-%d}" time="{now:%H:%M:%S}">',
           f"<Units>{units}</Units>",
           f'<Application name="PCS-View" version="3.0.0"/>',
           f'<Surfaces><Surface name="{escape(name)}"><Definition surfType="TIN"><Pnts>']
    out += [f'<P id="{i + 1}">{p[1]:.4f} {p[0]:.4f} {p[2]:.4f}</P>' for i, p in enumerate(v)]
    out.append("</Pnts><Faces>")
    out += [f"<F>{a + 1} {b + 1} {c + 1}</F>" for a, b, c in tin.tri]
    out.append("</Faces></Definition></Surface></Surfaces></LandXML>")
    return "\n".join(out)


def sections_csv(rows) -> str:
    lines = ["station,status,design_z,cut_area,fill_area,interval_cut_volume,interval_fill_volume,mass_ordinate"]
    f = lambda v: "" if v is None else f"{v:.4f}"  # noqa: E731
    for r in rows:
        lines.append(",".join([f"{r['station']:.3f}", r.get("status", ""), f(r.get("design_z")), f(r.get("cut_area")),
                               f(r.get("fill_area")), f(r.get("interval_cut")), f(r.get("interval_fill")),
                               f(r.get("mass_ordinate"))]))
    return "\n".join(lines) + "\n"
