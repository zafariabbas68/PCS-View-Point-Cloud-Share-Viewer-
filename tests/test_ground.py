import numpy as np
from pcsview.filters import classify_ground, height_above_ground, quality_report, statistical_outliers
from pcsview.surface import TIN, grid_reduce
from tests.scene import make_scene, terrain


def _scores(xyz, truth, g):
    tp, fp, fn = (g & truth).sum(), (g & ~truth).sum(), (~g & truth).sum()
    return tp / (tp + fp), tp / (tp + fn)


def test_ground_filter_on_site_with_buildings_and_trees():
    xyz, truth, _ = make_scene()
    g = classify_ground(xyz)
    prec, rec = _scores(xyz, truth, g)
    assert prec > 0.995 and rec > 0.98
    tin = TIN.build(grid_reduce(xyz[g], 1.0, "mean"))
    gx, gy = np.meshgrid(np.arange(5, 195, 2.0), np.arange(5, 195, 2.0))
    err = tin.z_at(gx.ravel(), gy.ravel()) - terrain(gx.ravel(), gy.ravel())
    err = err[np.isfinite(err)]
    assert np.sqrt(np.mean(err ** 2)) < 0.05
    assert np.percentile(np.abs(err), 99) < 0.10          # 99% of the DTM within 10 cm of truth
    assert (np.abs(err) > 0.10).mean() < 0.02             # residual error is local (low canopy edges)


def test_known_limitation_object_larger_than_window_and_remedy():
    r = np.random.default_rng(2)
    n = 120000
    x, y = r.uniform(0, 300, n), r.uniform(0, 300, n)
    z = terrain(x, y)
    big = (np.abs(x - 150) < 40) & (np.abs(y - 150) < 40)     # 80 m wide warehouse
    z[big] += 10
    xyz = np.column_stack([x, y, z])
    truth = ~big
    small_window = classify_ground(xyz, max_window=33)
    large_window = classify_ground(xyz, max_window=100)
    p1, _ = _scores(xyz, truth, small_window)
    p2, r2 = _scores(xyz, truth, large_window)
    fp_small = (small_window & ~truth).sum()
    fp_large = (large_window & ~truth).sum()
    # the documented failure mode: part of the building roof is kept as ground
    assert fp_small > 1000 and p1 < 0.98
    # remedy: a window larger than the biggest object removes (almost) all of it
    assert fp_large < fp_small / 20 and p2 > 0.995 and r2 > 0.9


def test_height_above_ground_recovers_object_heights():
    xyz, truth, boxes = make_scene()
    g = classify_ground(xyz)
    h = height_above_ground(xyz, g, 1.0)
    bx, by = boxes[0]
    roof = (np.abs(xyz[:, 0] - bx) < 8) & (np.abs(xyz[:, 1] - by) < 8)
    assert np.median(h[roof]) == np.float64(np.median(h[roof])) and abs(np.median(h[roof]) - 8.0) < 0.15


def test_outliers_and_quality_report():
    r = np.random.default_rng(0)
    xyz = np.column_stack([r.uniform(0, 100, 20000), r.uniform(0, 100, 20000), r.normal(10, 0.1, 20000)])
    xyz[:30, 2] += 500
    mask = statistical_outliers(xyz, k=10, std_ratio=3)
    assert mask[:30].all() or mask[:30].mean() > 0.9
    q = quality_report(xyz)
    assert q["points"] == 20000 and 0.5 < q["nominal_spacing"] < 1.2
    assert any("noise" in w.lower() or "outlier" in w.lower() or "vertical" in w.lower() for w in q["warnings"])
    geo = np.column_stack([r.uniform(11.0, 11.01, 500), r.uniform(45.0, 45.01, 500), r.uniform(0, 10, 500)])
    assert any("degrees" in w for w in quality_report(geo)["warnings"])


def test_smooth_conical_mound_is_not_eroded_in_small_steps():
    """Regression: a stockpile-like cone used to survive the filter entirely, because each opening step
    lowered it by less than that step's threshold."""
    from tests.synth import cone_on_ground
    pts = cone_on_ground(10, 5, lambda x, y: 3.0 + 0 * x)
    r, h = np.hypot(pts[:, 0], pts[:, 1]), pts[:, 2] - 3.0
    on_cone = (r <= 10) & (h > 0.05)
    g = classify_ground(pts)                       # defaults: objects must exceed max_dh = 2.5 m
    assert h[g].max() <= 2.5 + 0.3 + 1e-9          # nothing above max_dh + tolerance is called ground
    g = classify_ground(pts, max_dh=0.5, initial_dh=0.1, tolerance=0.15)
    assert h[g].max() < 0.7
    assert (g & on_cone).sum() / on_cone.sum() < 0.2
    assert g[r > 10.6].all()                       # the real flat ground is all kept


# ---- comparison against a file's own classes -------------------------------------------------
from pcsview.filters import compare_ground


def test_compare_ground_exact_counts_and_breakdown():
    ref = np.array([2, 2, 2, 2, 6, 6, 5, 9, 1, 0])          # file classes
    mine = np.array([1, 1, 1, 0, 0, 1, 1, 1, 1, 1], bool)  # my ground flags (True = ground)
    mine = np.array([True, True, True, False, False, True, False, True, True, False])
    r = compare_ground(ref, mine)
    # scored = all but the last two (classes 1 and 0): 8 points
    assert r["scored_points"] == 8 and r["unscored_unclassified"] == 2
    assert (r["both_ground"], r["false_ground"], r["missed_ground"], r["both_non_ground"]) == (3, 2, 1, 2)
    assert r["false_ground_by_class"] == {"building": 1, "water": 1}
    assert r["unclassified_called_ground"] == 1           # the class-1 point I flagged ground
    assert abs(r["precision_pct"] - 60.0) < 1e-9 and abs(r["recall_pct"] - 75.0) < 1e-9
    assert abs(r["agreement_pct"] - 62.5) < 1e-9


def test_compare_ground_perfect_and_map():
    xyz, truth, _ = make_scene()
    ref = np.where(truth, 2, 5).astype(np.uint8)
    r = compare_ground(ref, truth, xyz[:, :2])
    assert r["false_ground"] == 0 and r["missed_ground"] == 0 and r["agreement_pct"] == 100.0
    vals = [v for v in r["map"]["values"] if v is not None]
    assert vals and max(abs(v) for v in vals) == 0.0


def test_compare_ground_map_marks_disagreement_where_it_is():
    xyz, truth, _ = make_scene()
    ref = np.where(truth, 2, 5).astype(np.uint8)
    mine = truth.copy()
    zone = (xyz[:, 0] < 40) & (xyz[:, 1] < 40) & ~truth     # I wrongly keep non-ground points in one corner
    mine[zone] = True
    r = compare_ground(ref, mine, xyz[:, :2])
    assert r["false_ground"] == int(zone.sum()) > 0 and r["missed_ground"] == 0
    m = r["map"]
    nx = m["nx"]
    bad = [(k % nx, k // nx) for k, v in enumerate(m["values"]) if v is not None and v > 0]
    assert bad and all(m["x0"] + (i + 1) * m["cell"] <= 40 + m["cell"] and m["y0"] + (j + 1) * m["cell"] <= 40 + m["cell"] for i, j in bad)
