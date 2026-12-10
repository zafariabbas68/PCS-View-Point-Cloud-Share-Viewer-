"""Synthetic site with known ground truth: rolling terrain, buildings, trees."""
import numpy as np


def terrain(x, y):
    return 100 + 0.05 * x + 0.8 * np.sin(x / 25.0) * np.cos(y / 30.0)


def make_scene(seed=7, size=200.0, density=2.0):
    r = np.random.default_rng(seed)
    n = int(size * size * density)
    x, y = r.uniform(0, size, n), r.uniform(0, size, n)
    z = terrain(x, y) + r.normal(0, 0.02, n)
    is_ground = np.ones(n, bool)
    # buildings: flat roofs 8 m above ground, 20x20 footprints
    boxes = [(30, 40), (120, 60), (70, 150)]
    for bx, by in boxes:
        m = (np.abs(x - bx) < 10) & (np.abs(y - by) < 10)
        # 70% of returns hit the roof, the rest ground around (kept as ground returns beneath edge)
        roof = m & (r.random(n) < 1.0)
        z[roof] = terrain(bx, by) + 8.0 + r.normal(0, 0.03, roof.sum())
        is_ground[roof] = False
    # trees: cones 6 m tall, radius 3 m; a third of returns inside crown reach the ground
    trees = r.uniform(20, size - 20, (60, 2))
    for tx, ty in trees:
        d = np.hypot(x - tx, y - ty)
        m = (d < 3.0) & is_ground
        hit = m & (r.random(n) < 0.7)
        z[hit] = terrain(x[hit], y[hit]) + 6.0 * (1 - d[hit] / 3.0) + 0.3
        is_ground[hit] = False
    return np.column_stack([x, y, z]), is_ground, boxes
