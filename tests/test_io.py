import struct
import numpy as np
import pytest
from pcsview.cloud import PointCloud
from pcsview.errors import PcsError
from pcsview.io import load_any
from pcsview.io.las import write_las, read_las
from pcsview.io.ply import write_ply, read_ply
from tests.synth import write_text_cloud


def _cloud(n=5000, rgb=True, seed=0):
    r = np.random.default_rng(seed)
    xyz = np.column_stack([r.uniform(500000, 500500, n), r.uniform(4500000, 4500500, n), r.uniform(100, 180, n)])
    c = PointCloud(xyz, intensity=r.integers(0, 60000, n).astype(np.uint16),
                   classification=r.integers(0, 10, n).astype(np.uint8))
    if rgb:
        c.rgb = r.integers(0, 256, (n, 3)).astype(np.uint8)
    return c


@pytest.mark.parametrize("rgb", [True, False])
def test_las_roundtrip_precision(tmp_path, rgb):
    c = _cloud(rgb=rgb)
    p = tmp_path / "a.las"
    write_las(p, c)
    back, info = read_las(p)
    assert len(back) == len(c)
    # quantisation to the 1 mm scale => error <= 0.5 mm, in float64 survey coordinates
    assert np.abs(back.xyz - c.xyz).max() <= 0.0005 + 1e-9
    assert np.array_equal(back.intensity, c.intensity)
    assert np.array_equal(back.classification, c.classification & 0x1F)
    if rgb:
        assert np.array_equal(back.rgb, c.rgb)
    else:
        assert back.rgb is None
    assert info["version"] == "1.2"


def test_las_header_bytes(tmp_path):
    c = _cloud(100)
    p = tmp_path / "h.las"
    write_las(p, c)
    h = p.read_bytes()[:227]
    assert h[:4] == b"LASF" and h[24] == 1 and h[25] == 2
    assert struct.unpack("<H", h[94:96])[0] == 227
    assert struct.unpack("<I", h[107:111])[0] == 100
    maxx, minx = struct.unpack("<2d", h[179:195])
    assert minx == pytest.approx(c.xyz[:, 0].min()) and maxx == pytest.approx(c.xyz[:, 0].max())


def test_las_truncated_and_decimation(tmp_path):
    c = _cloud(1000)
    p = tmp_path / "t.las"
    write_las(p, c)
    data = p.read_bytes()
    (tmp_path / "cut.las").write_bytes(data[: 227 + 34 * 400 + 7])
    back, info = read_las(tmp_path / "cut.las")
    assert len(back) == 400 and any("truncated" in w for w in info["warnings"])
    back, info = read_las(p, max_points=300)
    assert len(back) <= 300 and any("Decimated" in w for w in info["warnings"])


def test_las_rejects_garbage(tmp_path):
    p = tmp_path / "x.las"
    p.write_bytes(b"not a las file" * 50)
    with pytest.raises(PcsError):
        read_las(p)


def test_ply_roundtrip_and_ascii(tmp_path):
    c = _cloud(300)
    p = tmp_path / "a.ply"
    write_ply(p, c)
    back, _ = read_ply(p)
    assert np.array_equal(back.xyz, c.xyz) and np.array_equal(back.rgb, c.rgb)
    a = tmp_path / "ascii.ply"
    rows = "\n".join(f"{x:.3f} {y:.3f} {z:.3f} 10 20 30" for x, y, z in c.xyz[:5])
    a.write_text("ply\nformat ascii 1.0\nelement vertex 5\nproperty double x\nproperty double y\nproperty double z\n"
                 "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n" + rows + "\n")
    back, _ = read_ply(a)
    assert len(back) == 5 and np.abs(back.xyz - c.xyz[:5]).max() < 1e-3 and (back.rgb == [10, 20, 30]).all()


def test_ply_big_endian(tmp_path):
    p = tmp_path / "be.ply"
    pts = np.array([[1.5, 2.5, 3.5], [4.0, 5.0, 6.0]], ">f4")
    p.write_bytes(b"ply\nformat binary_big_endian 1.0\nelement vertex 2\nproperty float x\nproperty float y\nproperty float z\nend_header\n" + pts.tobytes())
    back, _ = read_ply(p)
    assert np.allclose(back.xyz, pts)


def test_text_formats(tmp_path):
    xyz = np.array([[1, 2, 3.5], [4, 5, 6.5], [7, 8, 9.5]])
    p = tmp_path / "plain.xyz"; write_text_cloud(p, xyz)
    assert np.allclose(load_any(p)[0].xyz, xyz)
    p = tmp_path / "hdr.csv"; write_text_cloud(p, xyz, header=["X", "Y", "Z"], delim=",")
    assert np.allclose(load_any(p)[0].xyz, xyz)
    p = tmp_path / "named.csv"
    p.write_text("Northing,Easting,Elevation,Red,Green,Blue\n2,1,3.5,255,0,0\n5,4,6.5,0,255,0\n8,7,9.5,0,0,255\n")
    c = load_any(p)[0]
    assert np.allclose(c.xyz[:, 0], [1, 4, 7]) and np.allclose(c.xyz[:, 1], [2, 5, 8])  # header names respected
    assert c.rgb.tolist() == [[255, 0, 0], [0, 255, 0], [0, 0, 255]]
    p = tmp_path / "a.pts"; p.write_text("3\n1 2 3\n4 5 6\n7 8 9\n")
    assert len(load_any(p)[0]) == 3


def test_proprietary_formats_are_refused_honestly(tmp_path):
    for ext in (".rwcx", ".rwi", ".e57"):
        p = tmp_path / f"scan{ext}"
        p.write_bytes(b"\0" * 64)
        with pytest.raises(PcsError) as e:
            load_any(p)
        assert "LAS" in e.value.message and e.value.status == 415
