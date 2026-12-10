import numpy as np
import pytest
from pcsview.surface import TIN
from pcsview.sections import Alignment, profile, cross_section, area_between, design_sections
from pcsview import roads
from pcsview.errors import PcsError
from tests.synth import grid_points


def test_alignment_stationing_and_normals():
    al = Alignment([[0, 0], [100, 0], [100, 100]], station_start=1000)
    assert al.length == 200
    x, y, tx, ty = al.locate(np.array([50, 150, 100]))
    assert np.allclose([x[0], y[0]], [50, 0]) and np.allclose([x[1], y[1]], [100, 50])
    assert np.allclose([tx[2], ty[2]], np.array([1, 1]) / np.sqrt(2))   # bisector at the PI
    assert al.stations(30).tolist() == [0, 30, 60, 90, 100, 120, 150, 180, 200]
    with pytest.raises(PcsError):
        Alignment([[0, 0]])


def test_profile_on_plane():
    t = TIN.build(grid_points(-10, 210, -10, 110, 3.0, lambda x, y: 0.02 * x + 0.01 * y, jitter=0.8))
    al = Alignment([[0, 0], [100, 0], [100, 100]], 500)
    p = profile(t, al, 10)
    s = np.array(p["station"]) - 500
    x, y = np.array(p["x"]), np.array(p["y"])
    assert np.allclose(p["z"], 0.02 * x + 0.01 * y, atol=1e-9) and p["coverage_pct"] == 100
    assert p["station"][0] == 500


def test_cross_section_orientation_left_positive():
    t = TIN.build(grid_points(-50, 150, -50, 50, 2.0, lambda x, y: y))      # z equals north coordinate
    al = Alignment([[0, 0], [100, 0]])
    off, z = cross_section(t, al, 50, 10, 10, 1.0)
    assert np.allclose(z, off, atol=1e-9)        # looking along +x, left is +y


def test_area_between_with_zero_crossing():
    off = np.array([-1.0, 0.0, 1.0])
    cut, fill, cov = area_between(off, off.copy(), np.zeros(3))      # existing z = offset vs design 0
    assert cut == pytest.approx(0.5) and fill == pytest.approx(0.5) and cov == 100
    off = np.array([0.0, 1.0, 2.0, 3.0]); d = np.array([1.0, 1.0, -1.0, -1.0])
    cut, fill, _ = area_between(off, d, np.zeros(4))
    assert cut == pytest.approx(1.0 + 0.25) and fill == pytest.approx(0.25 + 1.0)


TEMPLATE = {"half_width_left": 5, "half_width_right": 5, "crossfall_left": 0, "crossfall_right": 0,
            "cut_slope": 2.0, "fill_slope": 2.0}


def _flat(z=0.0, size=400):
    return TIN.build(grid_points(-50, 150, -60, 60, 2.0, lambda x, y: z + 0 * x, jitter=0.5))


def test_fill_section_area_and_volume_closed_form():
    # existing flat at 0, design 1 m above: top 10 m, side slopes 2:1 -> base 14 m -> area (10+14)/2*1 = 12
    t = _flat()
    al = Alignment([[0, 0], [100, 0]])
    r = design_sections(t, al, 10, [[0, 1.0], [100, 1.0]], TEMPLATE)
    assert all(s["fill_area"] == pytest.approx(12.0, rel=1e-6) and s["cut_area"] == pytest.approx(0, abs=1e-9) for s in r["sections"])
    assert r["total_fill"] == pytest.approx(1200.0, rel=1e-6) and r["total_cut"] == pytest.approx(0, abs=1e-6)
    assert not r["warnings"]


def test_cut_section_area_closed_form():
    t = _flat()
    r = design_sections(t, Alignment([[0, 0], [100, 0]]), 10, [[0, -1.0], [100, -1.0]], {**TEMPLATE, "cut_slope": 1.5})
    # top 10, base 10 + 2*1.5 = 13 -> (10 + 13) / 2 * 1 = 11.5
    assert all(s["cut_area"] == pytest.approx(11.5, rel=1e-6) for s in r["sections"])
    assert r["total_cut"] == pytest.approx(1150.0, rel=1e-6)


def test_grade_along_sloping_ground_gives_constant_sections():
    t = TIN.build(grid_points(-50, 150, -60, 60, 2.0, lambda x, y: 0.02 * x + 0 * y, jitter=0.5))
    r = design_sections(t, Alignment([[0, 0], [100, 0]]), 10, [[0, 1.0], [100, 3.0]], TEMPLATE)   # design = ground + 1
    assert r["total_fill"] == pytest.approx(1200.0, rel=1e-6)


def test_sidehill_section_matches_hand_derivation():
    # ground rises 10% to the left (+y). Flat template at design 0, slopes 2:1.
    # Hand solution (see derivation): cut = fill = 1.5625 m^2 per section.
    t = TIN.build(grid_points(-50, 150, -60, 60, 2.0, lambda x, y: 0.1 * y))
    r = design_sections(t, Alignment([[0, 0], [100, 0]]), 20, [[0, 0.0], [100, 0.0]], TEMPLATE, step=0.05)
    for s in r["sections"]:
        assert s["cut_area"] == pytest.approx(1.5625, rel=2e-3) and s["fill_area"] == pytest.approx(1.5625, rel=2e-3)
        assert abs(abs(s["catch_left"][0]) - 6.25) < 0.01 and abs(abs(s["catch_right"][0]) - 6.25) < 0.01


def test_mass_haul_and_shrink():
    t = TIN.build(grid_points(-50, 150, -60, 60, 2.0, lambda x, y: 0 * x))
    r = design_sections(t, Alignment([[0, 0], [100, 0]]), 10, [[0, 1.0], [100, 1.0]], TEMPLATE, shrink=1.2)
    assert r["sections"][-1]["mass_ordinate"] == pytest.approx(-1200 * 1.2, rel=1e-6)


def test_stations_outside_surface_are_flagged_not_silently_counted():
    t = TIN.build(grid_points(0, 50, -30, 30, 2.0, lambda x, y: 0 * x))
    r = design_sections(t, Alignment([[0, 0], [100, 0]]), 10, [[0, 1.0], [100, 1.0]], TEMPLATE)
    assert r["warnings"] and r["total_fill"] < 12 * 100
    assert any(s["status"] != "ok" for s in r["sections"])


def test_road_formulas_against_hand_calculations():
    assert roads.minimum_radius(80, 0.06, 0.14)["min_radius_m"] == pytest.approx(6400 / (127 * 0.20), rel=1e-12)
    assert roads.minimum_radius(80, 0.06, 0.14)["min_radius_m"] == pytest.approx(251.97, abs=0.01)
    s = roads.required_superelevation(80, 250, f=0.14)
    assert s["superelevation"] == pytest.approx(6400 / (127 * 250) - 0.14, rel=1e-12) and s["superelevation_pct"] == pytest.approx(6.16, abs=0.01)
    assert roads.required_superelevation(40, 2000, f=0.16)["superelevation"] == 0
    ssd = roads.stopping_sight_distance(80)
    assert ssd["ssd_m"] == pytest.approx(0.278 * 80 * 2.5 + 6400 / (254 * 3.4 / 9.81), rel=1e-12) and ssd["ssd_m"] == pytest.approx(128.3, abs=0.2)
    assert roads.stopping_sight_distance(80, grade=-0.03)["ssd_m"] > ssd["ssd_m"] > roads.stopping_sight_distance(80, grade=0.03)["ssd_m"]
    c = roads.horizontal_curve(300, 40)
    assert c["tangent_length"] == pytest.approx(109.19, abs=0.01) and c["curve_length"] == pytest.approx(209.44, abs=0.01)
    assert c["long_chord"] == pytest.approx(205.21, abs=0.01) and c["external"] == pytest.approx(19.25, abs=0.01)
    assert c["middle_ordinate"] == pytest.approx(18.10, abs=0.01)
    for bad in (0, -5, float("nan")):
        with pytest.raises(PcsError):
            roads.minimum_radius(bad)
