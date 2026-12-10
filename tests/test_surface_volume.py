import numpy as np
import pytest
from pcsview.surface import TIN, grid_reduce, points_in_polygon, pos_part_integral
from pcsview.volume import stockpile_volume, cut_fill, fit_plane
from tests.synth import grid_points, cone_on_ground


def test_pos_part_integral_matches_numeric():
    rng = np.random.default_rng(3)
    for _ in range(200):
        tri = rng.normal(size=(3, 2))
        h = rng.normal(size=3)
        d1, d2 = tri[1] - tri[0], tri[2] - tri[0]
        area = 0.5 * abs(d1[0] * d2[1] - d1[1] * d2[0])
        # numeric: sample barycentric midpoint grid
        n = 400
        i, j = np.meshgrid(np.arange(n), np.arange(n))
        m = i + j < n
        u, v = (i[m] + 1 / 3) / n, (j[m] + 1 / 3) / n
        hv = h[0] * (1 - u - v) + h[1] * u + h[2] * v
        # include upper triangles for completeness
        m2 = i + j < n - 1
        u2, v2 = (i[m2] + 2 / 3) / n, (j[m2] + 2 / 3) / n
        hv2 = h[0] * (1 - u2 - v2) + h[1] * u2 + h[2] * v2
        num = (np.maximum(hv, 0).sum() + np.maximum(hv2, 0).sum()) / n ** 2 * area
        ex = pos_part_integral(h[None], np.array([area]))[0]
        assert ex == pytest.approx(num, rel=2e-3, abs=1e-4)


def test_plane_volume_exact():
    pts = grid_points(0, 100, 0, 100, 2.5, lambda x, y: 2 + 0.1 * x, jitter=0.9)
    t = TIN.build(pts)
    v = t.volumes_vs_plane(0.0)
    assert v["above"] == pytest.approx(70000.0, rel=1e-9)
    assert v["below"] == pytest.approx(0.0, abs=1e-6)
    assert v["area_2d"] == pytest.approx(10000.0, rel=1e-9)


def test_plane_straddling_datum_exact():
    pts = grid_points(0, 100, 0, 100, 2.5, lambda x, y: 0.1 * (x - 50), jitter=0.9)
    v = TIN.build(pts).volumes_vs_plane(0.0)
    assert v["above"] == pytest.approx(12500.0, rel=1e-9)
    assert v["below"] == pytest.approx(12500.0, rel=1e-9)


def test_sloped_datum_plane():
    pts = grid_points(0, 50, 0, 50, 2.0, lambda x, y: 5 + 0.2 * x + 0.1 * y, jitter=0.7)
    v = TIN.build(pts).volumes_vs_plane(2.0, 0.2, 0.1)      # surface is 3 above the plane everywhere
    assert v["above"] == pytest.approx(3 * 2500, rel=1e-9) and v["below"] == pytest.approx(0, abs=1e-6)


def test_cone_volume_with_plane_base():
    pts = cone_on_ground(10, 5, lambda x, y: 3.0 + 0 * x)
    t = TIN.build(pts)
    exact = np.pi * 10 ** 2 * 5 / 3
    r = stockpile_volume(t, base={"type": "elevation", "value": 3.0})
    assert r["volume_above_base"] == pytest.approx(exact, rel=0.01)


def _circle(r, n=180):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([r * np.cos(a), r * np.sin(a)]).tolist()


@pytest.mark.parametrize("ground", [lambda x, y: 3.0 + 0 * x, lambda x, y: 3.0 + 0.05 * x - 0.03 * y])
@pytest.mark.parametrize("base", ["plane", "triangulated"])
def test_stockpile_with_boundary_base(ground, base):
    t = TIN.build(cone_on_ground(10, 5, ground))
    r = stockpile_volume(t, polygon=_circle(12.5), base={"type": base})
    exact = np.pi * 10 ** 2 * 5 / 3
    assert r["volume_above_base"] == pytest.approx(exact, rel=0.015)
    assert r["convergence_pct"] < 1.0
    if base == "plane":
        assert r["base"]["fit_rms"] < 0.01


def test_plane_fit_rejects_outlier_ring_points():
    xy = np.random.default_rng(0).uniform(-10, 10, (200, 2))
    z = 1.0 + 0.05 * xy[:, 0]
    z[:10] += 2.0     # a few ring points sit on the pile toe / a vehicle
    (a, b, c), rms, used, rms_all = fit_plane(np.column_stack([xy, z]))
    assert a == pytest.approx(1.0, abs=1e-6) and b == pytest.approx(0.05, abs=1e-6) and used == 190


def test_cut_fill_surfaces_exact_linear():
    ex = TIN.build(grid_points(0, 100, 0, 100, 2.0, lambda x, y: 0 * x, jitter=0.5))
    des = TIN.build(grid_points(-5, 105, -5, 105, 2.0, lambda x, y: 1 + 0.02 * x, jitter=0.5))
    r = cut_fill(ex, {"type": "surface", "tin": des}, cell=2.0)
    assert r["fill"] == pytest.approx(20000.0, rel=1e-4) and r["cut"] == pytest.approx(0.0, abs=1e-3)
    assert r["net_cut_minus_fill"] == pytest.approx(-20000.0, rel=1e-4)


def test_cut_fill_polygon_and_signs():
    ex = TIN.build(grid_points(0, 100, 0, 100, 2.0, lambda x, y: 2 + 0 * x))
    r = cut_fill(ex, {"type": "elevation", "value": 0.0}, polygon=[[10, 10], [20, 10], [20, 20], [10, 20]], cell=0.5)
    assert r["cut"] == pytest.approx(200.0, rel=1e-3) and r["fill"] == pytest.approx(0, abs=1e-6)
    r = cut_fill(ex, {"type": "elevation", "value": 5.0})
    assert r["fill"] == pytest.approx(3 * 10000, rel=1e-9) and r["cut"] == pytest.approx(0, abs=1e-6)
    assert r["net_cut_minus_fill"] < 0


def test_voids_are_not_bridged():
    pts = grid_points(0, 100, 0, 100, 2.0, lambda x, y: 0 * x)
    hole = np.hypot(pts[:, 0] - 50, pts[:, 1] - 50) < 25
    pts = pts[~hole]
    t = TIN.build(pts, max_edge=6.0)
    assert np.isnan(t.z_at(50, 50))
    assert np.isfinite(t.z_at(5, 5))
    assert t.area_2d() < 10000 - 0.8 * np.pi * 25 ** 2
    assert t.stats["dropped_long_edge"] > 0


def test_z_at_matches_plane_and_nan_outside():
    t = TIN.build(grid_points(0, 10, 0, 10, 1.0, lambda x, y: 1 + 2 * x - y, jitter=0.3))
    q = np.random.default_rng(1).uniform(0.5, 9.5, (500, 2))
    assert np.allclose(t.z_at(q[:, 0], q[:, 1]), 1 + 2 * q[:, 0] - q[:, 1], atol=1e-9)
    assert np.isnan(t.z_at(-5, 5))


def test_survey_coordinates_keep_precision():
    # large UTM-like coordinates must not degrade volumes (float32 would)
    pts = grid_points(0, 100, 0, 100, 2.5, lambda x, y: 2 + 0 * x, jitter=0.9) + np.array([500000.0, 4500000.0, 0])
    r = stockpile_volume(TIN.build(pts), base={"type": "elevation", "value": 0.0})
    assert r["volume_above_base"] == pytest.approx(20000.0, rel=1e-9)


def test_grid_reduce_and_polygon():
    p = np.array([[0.1, 0.1, 1], [0.2, 0.2, 3], [5.5, 5.5, 7]])
    g = grid_reduce(p, 1.0, "mean")
    assert len(g) == 2 and sorted(g[:, 2]) == [2.0, 7.0]
    sq = np.array([[0, 0], [4, 0], [4, 4], [0, 4]])
    x = np.array([1.0, 5.0, 3.9, -0.1]); y = np.array([1.0, 1.0, 3.9, 2.0])
    assert points_in_polygon(x, y, sq).tolist() == [True, False, True, False]


def test_curved_terrain_is_flagged_not_silent():
    """Ground under a pile on curved terrain cannot be observed. The result must say so, with a size."""
    g = lambda x, y: 3.0 + 0.02 * (x ** 2 - y ** 2)   # saddle: ring is far from planar
    t = TIN.build(cone_on_ground(10, 5, g, outer=40))
    r = stockpile_volume(t, polygon=_circle(12.5), base={"type": "plane"})
    assert r["base"]["ring_rms_about_plane"] > 0.15
    assert any("not planar" in w for w in r["warnings"])
    assert r["volume_uncertainty_estimate"] > 0.05 * r["volume_above_base"]


def test_clean_ring_has_no_warning_and_small_uncertainty():
    t = TIN.build(cone_on_ground(10, 5, lambda x, y: 3.0 + 0 * x))
    r = stockpile_volume(t, polygon=_circle(12.5), base={"type": "plane"})
    assert not r["warnings"] and r["volume_uncertainty_estimate"] < 0.01 * r["volume_above_base"]
    assert stockpile_volume(t, polygon=_circle(12.5), base={"type": "lowest"})["warnings"]
