"""End-to-end tests against a real running server."""
import socket
import threading
import time

import numpy as np
import pytest
import requests
import uvicorn

from pcsview.api import create_app
from pcsview.cloud import PointCloud
from pcsview.config import Settings
from pcsview.io.las import write_las, read_las
from tests.synth import cone_on_ground


def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    st = Settings(data_dir=root, max_upload_mb=5, api_key="")
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(st), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True); th.start()
    for _ in range(100):
        try:
            requests.get(f"http://127.0.0.1:{port}/api/health", timeout=0.2); break
        except Exception:
            time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", root
    srv.should_exit = True; th.join(5)


@pytest.fixture(scope="module")
def dataset(server, tmp_path_factory):
    base, _ = server
    pts = cone_on_ground(10, 5, lambda x, y: 3.0 + 0 * x) + np.array([500000.0, 4500000.0, 100.0])
    p = tmp_path_factory.mktemp("up") / "pile.las"
    write_las(p, PointCloud(pts))
    r = requests.post(f"{base}/api/datasets", params={"filename": "pile.las"}, data=p.read_bytes())
    assert r.status_code == 201, r.text
    return r.json()


def circle(cx, cy, r, n=120):
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([cx + r * np.cos(a), cy + r * np.sin(a)]).tolist()


def test_health_info_and_headers(server):
    base, _ = server
    r = requests.get(f"{base}/api/info"); j = r.json()
    assert j["version"] and ".las" in j["formats"] and r.headers["x-content-type-options"] == "nosniff"
    assert requests.get(f"{base}/").status_code == 200       # frontend served


def test_upload_meta_and_hash(server, dataset):
    import hashlib
    assert dataset["point_count"] > 1000 and dataset["sha256"] and dataset["bounds_min"][0] > 499900
    assert dataset["unit"] == "m" and dataset["revision"] == 0


def test_points_binary_lod_is_float32_relative_with_float64_origin(server, dataset):
    base, _ = server
    r = requests.get(f"{base}/api/datasets/{dataset['id']}/points", params={"max": 2000})
    n = int(r.headers["X-Count"]); origin = [float(v) for v in r.headers["X-Origin"].split(",")]
    assert 1000 <= n <= 3000 and len(r.content) == n * 12
    rel = np.frombuffer(r.content, np.float32).reshape(-1, 3)
    assert rel.max() < 100 and origin[0] >= 499900     # small local numbers, big origin kept separately


def test_volume_stockpile_matches_analytic(server, dataset):
    base, _ = server
    poly = circle(500000, 4500000, 12.5)
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/volume", json={"polygon": poly, "base": {"type": "plane"}})
    assert r.status_code == 200, r.text
    j = r.json()
    exact = np.pi * 100 * 5 / 3
    assert j["volume_above_base"] == pytest.approx(exact, rel=0.02)
    assert j["base"]["fit_rms"] < 0.01 and j["result_id"]
    rep = requests.get(f"{base}/api/results/{j['result_id']}/report")
    assert rep.status_code == 200 and dataset["sha256"] in rep.text and "Sign convention" in rep.text


def test_cutfill_plane_exact(server, dataset):
    base, _ = server
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/cutfill", json={"design": {"type": "elevation", "value": 103.0}}).json()
    t = requests.post(f"{base}/api/datasets/{dataset['id']}/volume", json={"base": {"type": "elevation", "value": 103.0}}).json()
    assert r["cut"] == pytest.approx(t["volume_above_base"], rel=1e-9) and r["cut"] == pytest.approx(np.pi * 100 * 5 / 3, rel=0.02)
    assert r["fill"] < 5 and r["preview"]["nx"] > 10


def test_ground_classification_then_ground_surface(server, dataset):
    base, _ = server
    assert requests.post(f"{base}/api/datasets/{dataset['id']}/volume", json={"surface": {"source": "ground"}, "base": {"type": "elevation", "value": 103}}).status_code == 400
    g = requests.post(f"{base}/api/datasets/{dataset['id']}/ground", json={"max_dh": 0.5, "initial_dh": 0.1, "tolerance": 0.15}).json()
    assert g["ground"] > 0 and g["non_ground"] > 0 and g["revision"] == 1
    m = requests.get(f"{base}/api/datasets/{dataset['id']}").json()
    assert m["has_classification"] and m["revision"] == 1
    # pile mostly removed from the ground surface (only the lowest few decimetres of the flank stay)
    v = requests.post(f"{base}/api/datasets/{dataset['id']}/volume", json={"surface": {"source": "ground"}, "base": {"type": "elevation", "value": 103.0}}).json()
    assert v["volume_above_base"] < 0.12 * np.pi * 100 * 5 / 3
    pts = requests.get(f"{base}/api/datasets/{dataset['id']}/points", params={"max": 5000})
    assert pts.headers["X-Has-Class"] == "1"


def test_contours_and_downloads(server, dataset):
    base, _ = server
    j = requests.post(f"{base}/api/datasets/{dataset['id']}/contours", json={"interval": 1.0}).json()
    elev = sorted({c["elevation"] for c in j["lines"] if c["closed"]})
    assert elev == [104.0, 105.0, 106.0, 107.0]
    dxf = requests.get(f"{base}/api/results/{j['result_id']}/download/dxf")
    assert dxf.status_code == 200 and dxf.text.startswith("0\nSECTION")
    gj = requests.get(f"{base}/api/results/{j['result_id']}/download/geojson").json()
    assert gj["type"] == "FeatureCollection" and len(gj["features"]) == j["count"]


def test_profile_and_sections(server, dataset):
    base, _ = server
    al = [[499985, 4500000], [500015, 4500000]]
    p = requests.post(f"{base}/api/datasets/{dataset['id']}/profile", json={"alignment": al, "step": 1.0}).json()
    assert max(z for z in p["z"] if z is not None) == pytest.approx(108.0, abs=0.3) and p["coverage_pct"] == 100
    s = requests.post(f"{base}/api/datasets/{dataset['id']}/sections", json={
        "alignment": al, "spacing": 5, "vertical": [[0, 103.0], [30, 103.0]], "step": 0.25,
        "template": {"half_width_left": 3, "half_width_right": 3, "crossfall_left": 0, "crossfall_right": 0, "cut_slope": 2, "fill_slope": 2}}).json()
    assert s["total_cut"] > 50 and s["sections"][3]["geometry"]["offset"]
    csv = requests.get(f"{base}/api/results/{s['result_id']}/download/csv")
    assert csv.text.splitlines()[0].startswith("station,")


def test_exports_roundtrip(server, dataset, tmp_path):
    base, _ = server
    r = requests.get(f"{base}/api/datasets/{dataset['id']}/export/las")
    f = tmp_path / "x.las"; f.write_bytes(r.content)
    back, _ = read_las(f)
    assert len(back) == dataset["point_count"] and back.xyz[:, 0].min() == pytest.approx(dataset["bounds_min"][0], abs=1e-3)
    assert requests.get(f"{base}/api/datasets/{dataset['id']}/export/csv").text.startswith("X,Y,Z")
    xml = requests.get(f"{base}/api/datasets/{dataset['id']}/export/landxml").text
    assert "<LandXML" in xml and 'surfType="TIN"' in xml
    assert requests.get(f"{base}/api/datasets/{dataset['id']}/export/exe").status_code == 400


def test_road_endpoints(server):
    base, _ = server
    r = requests.post(f"{base}/api/road/min-radius", json={"speed_kmh": 80, "e_max": 0.06, "f": 0.14}).json()
    assert r["min_radius_m"] == pytest.approx(251.97, abs=0.01)
    assert requests.post(f"{base}/api/road/min-radius", json={"speed_kmh": -1}).status_code == 400
    assert requests.post(f"{base}/api/road/nothing", json={"speed_kmh": 50}).status_code == 404


def test_qa_endpoint_is_valid_json_without_nan(server, dataset):
    base, _ = server
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/qa")
    assert r.status_code == 200
    q = r.json()
    assert q["points"] == dataset["point_count"] and q["classification_counts"]


def test_error_handling(server, dataset):
    base, _ = server
    assert requests.get(f"{base}/api/datasets/{'0' * 32}").status_code == 404
    assert requests.get(f"{base}/api/datasets/..%2f..%2fetc").status_code == 404
    assert requests.get(f"{base}/api/datasets/not-an-id/points").status_code == 404
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/volume", data="{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/volume", json={"polygon": [[0, 0], [1, 1]]})
    assert r.status_code == 400
    r = requests.post(f"{base}/api/datasets/{dataset['id']}/contours", json={"interval": -1})
    assert r.status_code == 422
    r = requests.post(f"{base}/api/datasets", params={"filename": "scan.rwcx"}, data=b"\0" * 100)
    assert r.status_code == 415 and "LAS" in r.json()["error"]["message"]
    r = requests.post(f"{base}/api/datasets", params={"filename": "big.las"}, data=b"\0" * (6 * 1024 * 1024))
    assert r.status_code == 413
    r = requests.post(f"{base}/api/datasets", params={"filename": "junk.las"}, data=b"junk" * 100)
    assert r.status_code == 400


def test_patch_and_delete(server, dataset):
    base, root = server
    r = requests.patch(f"{base}/api/datasets/{dataset['id']}", json={"name": "Stockpile A", "unit": "ft", "crs": "EPSG:25832"}).json()
    assert r["name"] == "Stockpile A" and r["unit"] == "ft" and r["crs"] == "EPSG:25832"
    assert requests.patch(f"{base}/api/datasets/{dataset['id']}", json={"unit": "furlong"}).status_code == 422
    assert requests.delete(f"{base}/api/datasets/{dataset['id']}").status_code == 204
    assert requests.get(f"{base}/api/datasets/{dataset['id']}").status_code == 404
    assert not list((root / "tmp").iterdir())               # no temp files leaked


def test_api_key_required_when_configured(tmp_path):
    st = Settings(data_dir=tmp_path, api_key="s3cret")
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(st), host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True); th.start()
    for _ in range(100):
        try:
            requests.get(f"http://127.0.0.1:{port}/api/health", timeout=0.2); break
        except Exception:
            time.sleep(0.05)
    b = f"http://127.0.0.1:{port}"
    assert requests.get(f"{b}/api/health").status_code == 200
    assert requests.get(f"{b}/api/datasets").status_code == 401
    assert requests.get(f"{b}/api/datasets", headers={"X-API-Key": "wrong"}).status_code == 401
    assert requests.get(f"{b}/api/datasets", headers={"X-API-Key": "s3cret"}).status_code == 200
    assert requests.get(f"{b}/api/datasets", headers={"Authorization": "Bearer s3cret"}).status_code == 200
    srv.should_exit = True; th.join(5)


def test_ground_comparison_uses_the_files_original_classes(server, tmp_path):
    from tests.scene import make_scene
    base, _ = server
    # a dataset without classes has nothing to compare against
    pts = cone_on_ground(10, 5, lambda x, y: 3.0 + 0 * x) + np.array([500000.0, 4500000.0, 100.0])
    p0 = tmp_path / "plain.las"; write_las(p0, PointCloud(pts))
    d0 = requests.post(f"{base}/api/datasets", params={"filename": "plain.las"}, data=p0.read_bytes()).json()
    assert requests.post(f"{base}/api/datasets/{d0['id']}/ground", json={}).json()["comparison"] is None
    # a dataset that arrives classified: 2 = ground, 5 = vegetation / structures
    xyz, truth, _ = make_scene()
    cls = np.where(truth, 2, 5).astype(np.uint8)
    p = tmp_path / "site.las"; write_las(p, PointCloud(xyz, classification=cls))
    d = requests.post(f"{base}/api/datasets", params={"filename": "site.las"}, data=p.read_bytes()).json()
    g = requests.post(f"{base}/api/datasets/{d['id']}/ground", json={"max_dh": 0.5, "initial_dh": 0.1, "tolerance": 0.15}).json()
    k = g["comparison"]
    assert k and k["scored_points"] == len(xyz) and k["both_ground"] + k["missed_ground"] == int(truth.sum())
    assert k["agreement_pct"] > 95 and k["map"]["nx"] > 1
    # a second, deliberately poor run is still scored against the FILE's classes, not against the first run
    g2 = requests.post(f"{base}/api/datasets/{d['id']}/ground", json={"max_dh": 20.0, "initial_dh": 5.0, "tolerance": 5.0, "max_window": 3}).json()
    k2 = g2["comparison"]
    assert k2["reference_ground"] == int(truth.sum()) == k["reference_ground"]
    assert k2["agreement_pct"] != k["agreement_pct"]
