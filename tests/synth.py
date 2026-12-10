"""Synthetic surfaces with known analytic answers."""
import numpy as np


def grid_points(x0, x1, y0, y1, step, fz, jitter=0.0, seed=1):
    xs = np.arange(x0, x1 + 1e-9, step)
    ys = np.arange(y0, y1 + 1e-9, step)
    X, Y = np.meshgrid(xs, ys)
    X, Y = X.ravel(), Y.ravel()
    if jitter:
        r = np.random.default_rng(seed)
        inner = (X > x0) & (X < x1) & (Y > y0) & (Y < y1)
        X = X + inner * r.uniform(-jitter, jitter, X.shape)
        Y = Y + inner * r.uniform(-jitter, jitter, Y.shape)
    return np.column_stack([X, Y, fz(X, Y)])


def cone_on_ground(radius=10.0, height=5.0, ground=lambda x, y: 3.0 + 0 * x, outer=25.0, step=1.0, nseg=360):
    """Cone of given radius/height sitting on a ground surface. Rings give a faithful cone."""
    pts = [grid_points(-outer, outer, -outer, outer, step, ground)]
    keep = np.hypot(pts[0][:, 0], pts[0][:, 1]) > radius + 0.5
    pts = [pts[0][keep]]
    for r in np.arange(0, radius + 1e-9, 0.5):
        n = 1 if r == 0 else max(8, int(nseg * r / radius))
        a = np.linspace(0, 2 * np.pi, n, endpoint=False)
        x, y = r * np.cos(a), r * np.sin(a)
        pts.append(np.column_stack([x, y, ground(x, y) + height * (1 - r / radius)]))
    return np.vstack(pts)


def write_text_cloud(path, xyz, header=None, delim=" "):
    with open(path, "w") as f:
        if header:
            f.write(delim.join(header) + "\n")
        for p in xyz:
            f.write(delim.join(f"{v:.4f}" for v in p) + "\n")
