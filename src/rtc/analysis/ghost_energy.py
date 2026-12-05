"""无镀膜表面的非偏振菲涅耳通量与几何鬼像平均辐照度估计。"""

from __future__ import annotations

import operator
from dataclasses import dataclass

import numpy as np

from .. import kernel
from ..coating import lens_catalog
from ..trace import RayBlock, launched, trace
from .ghost import GhostPath, ghost_path, spot_radius
from .ghost_coating import coated_power
from .sampling import require_uniform_pupil
from .spot import _grid


def uncoated_reflectance(n_in, n_out, cosine):
    """两个无吸收介质界面的非偏振功率反射率，cosine 是从 n_in 侧量的入射角余弦。"""
    if not (np.isfinite(n_in) and np.isfinite(n_out) and n_in > 0 and n_out > 0):
        raise ValueError("refractive indices must be finite and positive")
    c = np.asarray(cosine, dtype=float)
    if not np.all(np.isfinite(c) & (c >= 0) & (c <= 1)):
        raise ValueError("incidence cosine must be between 0 and 1")
    if n_in == n_out:
        return np.zeros_like(c)
    ct = np.sqrt(np.maximum(0., 1 - (n_in / n_out) ** 2 * (1 - c ** 2)))
    ds, dp = n_in * c + n_out * ct, n_out * c + n_in * ct
    rs = np.divide(n_in * c - n_out * ct, ds, out=np.ones_like(c), where=ds != 0)
    rp = np.divide(n_out * c - n_in * ct, dp, out=np.ones_like(c), where=dp != 0)
    return .5 * (rs ** 2 + rp ** 2)


@dataclass(frozen=True)
class GhostImage:
    """归一化入瞳内等面积采样。power 为通过功率占入射通量的比例，rms 为相对几何质心的 RMS 半径。"""

    path: GhostPath
    rays: RayBlock
    ray_power: np.ndarray
    ghost_power: float
    nominal_power: float
    ghost_rms: float | None
    nominal_rms: float | None
    irradiance_ratio: float | None


def _power(path, block, interfaces, reflectance):
    system = path.system
    power = ((block.error == 0) & (block.vig == 0)).astype(float)
    for k, it in enumerate(system.items):
        if it.reflect and it.index not in interfaces:
            continue
        n1, n2 = interfaces.get(it.index, (abs(it.n_after), abs(system.n_before(k))))
        keep = power > 0
        if not np.any(keep):
            break
        _, dx, dy = it.shape.sag(block.x[keep, k], block.y[keep, k])
        cosine = np.abs(block.n[keep, k] - dx * block.l[keep, k] - dy * block.m[keep, k]) / np.sqrt(1 + dx ** 2 + dy ** 2)
        r = np.asarray(reflectance(path.original[k], n1, n2, np.minimum(cosine, 1.)), dtype=float)
        if not np.all(np.isfinite(r) & (r >= 0.) & (r <= 1.)):
            raise ValueError("surface power reflectance must be finite and between 0 and 1")
        power[keep] *= r if it.reflect else 1 - r
    return power


def ghost_image(system, first, second, *, hx=0., hy=0., density=12, reflectance=None, catalog=None):
    """同一物理入瞳在名义镜头和双反射镜头上的轴外/轴上实光线。density 为单位半径上的方格数，格心等权。
    在 RMS 等效圆盘上以通量除面积估计两像的平均辐照度比，几何点像或名义像无能量时返回 None。
    保留往返路段的实际介质。存在镀膜或传入 CoatingFile 时按入射方向累计膜层的偏振透射、反射及玻璃吸收。
    无镀膜的默认几何估计忽略玻璃吸收，原有反射镜视为无损。可传入函数
    reflectance(原面号, 入射折射率, 另一侧折射率, 角余弦数组) 指定反射率。透射通过光路反向的互易反射率计算。
    折射率跳变处若通过理想透镜或衍射偏转光线，则无法从出射角反推菲涅耳入射角。
    """
    require_uniform_pupil(system.lens)
    if catalog is not None and reflectance is not None:
        raise ValueError("choose either a coating catalog or a scalar reflectance callback")
    if reflectance is None and catalog is None and any(it.surface.coating for it in system.items):
        catalog = lens_catalog(system.lens)
    density = operator.index(density)
    if not 1 <= density <= 128 or not np.isfinite([hx, hy]).all():
        raise ValueError("require a finite field and pupil density 1–128")
    path = ghost_path(system, first, second, physical_media=True)
    for k, item in enumerate(system.items):
        if abs(system.n_before(k)) == abs(item.n_after):
            continue
        if item.shape.diffractive:
            row = item.shape.row()
            if row[kernel.ORDER] and row[kernel.NTERM]:
                raise NotImplementedError(f"surface {item.index} ({item.type}): Fresnel incidence after diffraction is unsupported")
        if item.focal or item.type == "PARAX_XY":
            raise NotImplementedError(f"surface {item.index} ({item.type}): Fresnel incidence after an ideal lens is unsupported")
    pupil = _grid(density, "midpoint")
    px, py = pupil.T
    vx, vy = system.vignetted_pupil(px, py, hx, hy)
    start = launched(system, vx, vy, hx, hy, None)
    nominal = trace(system, px, py, hx, hy, start=start)
    ghost = trace(path.system, px, py, hx, hy, start=start)
    direct = GhostPath(system, tuple(it.index for it in system.items), ())
    if catalog is not None:
        power = coated_power(system, path, ghost, start, catalog)
        nominal_power = float(coated_power(system, direct, nominal, start, catalog).mean())
    else:
        if reflectance is None:
            def reflectance(surface, n1, n2, cosine):
                return uncoated_reflectance(n1, n2, cosine)
        interfaces = {path.bounces[0]: (abs(system.n_before(first - 1)), abs(system.items[first - 1].n_after)),
                      path.bounces[1]: (abs(system.items[second - 1].n_after), abs(system.n_before(second - 1)))}
        power = _power(path, ghost, interfaces, reflectance)
        nominal_power = float(_power(direct, nominal, {}, reflectance).mean())
    ghost_power = float(power.mean())
    nominal_rms, ghost_rms = spot_radius(nominal), spot_radius(ghost)
    ratio = None
    if nominal_power and nominal_rms:
        if ghost_power == 0.:
            ratio = 0.
        elif ghost_rms:
            ratio = (ghost_power / nominal_power) * (nominal_rms / ghost_rms) ** 2
    return GhostImage(path, ghost, power, ghost_power, nominal_power, ghost_rms, nominal_rms, ratio)
