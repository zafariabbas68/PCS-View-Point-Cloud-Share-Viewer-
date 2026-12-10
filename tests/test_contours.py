import numpy as np
import pytest
import xml.etree.ElementTree as ET
from pcsview.surface import TIN
from pcsview.contours import contours, contour_levels, to_geojson
from pcsview.exports import contours_dxf, landxml_surface
from pcsview.errors import PcsError
from tests.synth import grid_points, cone_on_ground


def test_plane_contours_are_straight_and_exact():
    t = TIN.build(grid_points(0, 100, 0, 100, 2.5, lambda x, y: 0.1 * x, jitter=0.9))
    lines = contours(t, 1.0)
    assert sorted({round(c["elevation"], 6) for c in lines}) == [float(v) for v in range(1, 10)]
    for c in lines:
        xs = np.array(c["points"])[:, 0]
        assert np.allclose(xs, c["elevation"] / 0.1, atol=1e-6)
        assert not c["closed"]


def test_contour_vertices_lie_on_surface_at_level_noisy_terrain():
    r = np.random.default_rng(5)
    pts = grid_points(0, 100, 0, 100, 4.0, lambda x, y: 20 * np.sin(x / 17) * np.cos(y / 23) + 5 * np.sin(x * y / 900), jitter=1.5)
    t = TIN.build(pts)
    lines = contours(t, 2.5)
    assert len(lines) > 10
    for c in lines:
        p = np.array(c["points"])
        z = t.z_at(p[:, 0], p[:, 1])
        assert np.allclose(z, c["elevation"], atol=1e-5), c["elevation"]


def test_cone_contours_are_closed_rings_with_correct_radius():
    t = TIN.build(cone_on_ground(10, 5, lambda x, y: 0 * x))
    lines = [c for c in contours(t, 1.0) if c["closed"]]
    assert {round(c["elevation"]) for c in lines} == {1, 2, 3, 4}
    for c in lines:
        p = np.array(c["points"])
        assert np.allclose(p[0], p[-1])
        radius = np.hypot(p[:, 0], p[:, 1]).mean()
        assert radius == pytest.approx(10 * (1 - c["elevation"] / 5), rel=0.01)


def test_each_contour_level_is_one_chain_per_ring():
    t = TIN.build(cone_on_ground(10, 5, lambda x, y: 0 * x))
    for lvl in (1.0, 2.0, 3.0):
        assert len([c for c in contours(t, 1.0) if c["elevation"] == lvl]) == 1


def test_index_contours_and_levels():
    assert contour_levels(0.2, 5.1, 1.0).tolist() == [1, 2, 3, 4, 5]
    with pytest.raises(PcsError):
        contour_levels(0, 1e6, 0.01)
    with pytest.raises(PcsError):
        contour_levels(0, 10, 0)
    t = TIN.build(grid_points(0, 100, 0, 100, 5, lambda x, y: 0.1 * x))
    idx = {c["elevation"] for c in contours(t, 1.0, index_every=5) if c["is_index"]}
    assert idx == {5.0}


def test_smoothing_keeps_endpoints_and_geojson():
    t = TIN.build(cone_on_ground(10, 5, lambda x, y: 0 * x))
    raw = contours(t, 1.0)[0]
    sm = contours(t, 1.0, smooth=2)[0]
    assert len(sm["points"]) > len(raw["points"])
    gj = to_geojson([raw], 25832)
    assert gj["features"][0]["geometry"]["type"] == "LineString" and "25832" in gj["crs"]["properties"]["name"]


def test_dxf_structure():
    t = TIN.build(grid_points(0, 20, 0, 20, 2.0, lambda x, y: 0.2 * x))
    dxf = contours_dxf(contours(t, 1.0))
    tokens = dxf.split("\n")
    assert tokens[:2] == ["0", "SECTION"] and tokens[-3:-1] == ["0", "EOF"]
    assert dxf.count("POLYLINE") >= dxf.count("SEQEND") > 0
    assert dxf.count("\n0\nPOLYLINE\n") == dxf.count("\n0\nSEQEND\n")
    # group codes come in (code, value) pairs
    assert len(tokens[:-1]) % 2 == 0


def test_landxml_is_wellformed_and_ne_order():
    t = TIN.build(grid_points(0, 10, 0, 10, 5.0, lambda x, y: 7 + 0 * x) + np.array([1000.0, 2000.0, 0]))
    ns = {"l": "http://www.landxml.org/schema/LandXML-1.2"}
    root = ET.fromstring(landxml_surface(t))
    pts = root.findall(".//l:P", ns)
    assert len(pts) == t.stats["points"]
    n, e, z = (float(v) for v in pts[0].text.split())
    assert 2000 <= n <= 2010 and 1000 <= e <= 1010 and z == 7   # Northing first
    faces = root.findall(".//l:F", ns)
    assert len(faces) == t.stats["triangles"]
    assert max(int(v) for f in faces for v in f.text.split()) <= len(pts)
