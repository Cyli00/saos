"""近轴矩阵对每轴传播两个实光线探针；两界面的近轴折射另算。"""

import numpy as np

from .grin_integrator import propagate


def paraxial_profile(profile):
    """近轴追迹忽略横向一阶漂移；Gradium 还忽略轴线的偏心和倾斜。"""
    p = profile.copy()
    kind = int(p[0].real)
    if kind == 4:
        p[[3, 5]] = 0.
    elif kind == 8:
        p[4:8] = 0.
    elif kind == 10:
        p[3] = 0.
    elif kind == 12:
        p[4:6] = 0.
    return p


def transfer(p, thickness, axis):
    """入口、出口均使用介质内斜率。在顶点平面用同斜率、反高度的两个探针解出四个矩阵元。"""
    probe = .002
    axial = np.sqrt(1. / (1. + probe * probe))
    rows = []
    for height in (probe, -probe):
        if axis == "x":
            x, y, l, m = height, 0., probe*axial, 0.
        else:
            x, y, l, m = 0., height, 0., probe*axial
        x, y, _, l, m, n, _ = propagate(p, x, y, 0., l, m, axial, thickness)
        rows.append(np.array((x, l/n) if axis == "x" else (y, m/n)))
    a, c = (rows[0]-rows[1])/(2.*probe)
    b, d = (rows[0]+rows[1])/(2.*probe)
    return a, b, c, d
