"""逐面光束足迹与随视场变化的通光比例。"""

from __future__ import annotations

import operator
from dataclasses import dataclass, replace

import numpy as np

from ..system import OpticalSystem
from ..trace import trace
from .sampling import reaches, selection


@dataclass(frozen=True)
class Footprint:
    """每条入射光线的局部交点、首个渐晕面和范围（mm）。"""

    xy: np.ndarray
    fields: np.ndarray
    waves: np.ndarray
    vignette: np.ndarray
    minimum: np.ndarray
    maximum: np.ndarray
    max_radius: float


def _disk(density):
    n = operator.index(density)
    if not 1 <= n <= 512:
        raise ValueError("pupil sampling out of range")
    u = np.arange(-n, n+1)*(1./n)
    x, y = np.meshgrid(u, u)
    inside = x*x+y*y <= 1
    return x[inside], y[inside]


def footprint(lens, *, surface=None, field=0, wave=None, density="ring", include_vignetted=False):
    """默认画主波长、所有场点在像面上的最外圈。整数 density 为方格半宽；可保留渐晕交点。"""
    fields, systems = selection(lens, field, lens.primary_wave if wave is None else wave)
    points, indices, waves, codes = [], [], [], []
    angles = np.radians(np.arange(360))
    for f, hx, hy in fields:
        for w, system in systems.items():
            surf = system.items[-1].index if surface is None else surface
            if density == "ring":
                px, py = np.cos(angles), np.sin(angles)
                radii = np.sqrt(np.arange(100, -1, -1)/100.)
            else:
                px, py = _disk(density)
                radii = (1.,)
            pending = np.arange(len(px))
            for r in radii:
                b = trace(system, r*px[pending], r*py[pending], hx, hy)
                k = b.surface_index.index(surf)
                ok = reaches(b, surf, False)
                if not include_vignetted:
                    ok &= (b.vig == 0) | (b.vig >= surf)
                points.append(np.column_stack((b.x[ok, k], b.y[ok, k])))
                indices.append(np.full(ok.sum(), f))
                waves.append(np.full(ok.sum(), w))
                codes.append(np.where(b.vig[ok] <= surf, b.vig[ok], 0))
                pending = pending[~ok]
                if not pending.size:
                    break
    xy = np.concatenate(points)
    if not len(xy):
        raise ValueError("no rays reach the footprint surface")
    return Footprint(xy, np.concatenate(indices), np.concatenate(waves), np.concatenate(codes),
                     xy.min(axis=0), xy.max(axis=0), float(np.linalg.norm(xy, axis=1).max()))


def vignetting_plot(lens, *, wave=None, density=10, intervals=20, scan="+y", remove_vignetting=True):
    """返回场值、有效光线数和总数。默认 21 个场点；density 为归一化光瞳半径的划分数。"""
    intervals = operator.index(intervals)
    if intervals < 1 or scan not in ("+x", "+y", "-x", "-y"):
        raise ValueError("invalid field scan")
    original = OpticalSystem(lens).lens
    freeze = remove_vignetting and np.any(original.vignetting)
    clean = replace(original, vignetting=[]) if freeze else original
    _, waves = selection(clean, 0, lens.primary_wave if wave is None else wave)
    if len(waves) != 1:
        raise ValueError("select one wavelength for a vignetting plot")
    system, = waves.values()
    px, py = _disk(density)
    h = np.arange(intervals+1)/intervals * (1 if scan[0] == "+" else -1)
    axis = int(scan[1] == "y")
    counts = []
    for v in h:
        hx, hy = (0, v) if axis else (v, 0)
        b = trace(system, px, py, hx, hy)
        ok = (b.error == 0) & (b.vig == 0)
        if freeze:
            for j, it in enumerate(system.items):
                if not it.surface.aperture_code and it.semi:
                    ok &= np.hypot(b.x[:, j], b.y[:, j]) <= it.semi + 1e-12
        counts.append(ok.sum())
    return {"field": h*system._field_scale()[axis], "count": np.array(counts),
            "total": len(px), "fraction": np.array(counts)/len(px)}
