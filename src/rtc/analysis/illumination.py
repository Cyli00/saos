"""相对照度与等效 F 数：在像方方向余弦平面积分单色有效光瞳面积。"""

from __future__ import annotations

import operator
from dataclasses import dataclass, replace

import numpy as np

from ..registry import register
from ..trace import trace
from .sampling import field_xy, require_focal, selection


@dataclass(frozen=True)
class Illumination:
    field: np.ndarray
    relative_illumination: np.ndarray
    effective_f_number: np.ndarray
    projected_solid_angle: np.ndarray
    reconciled: bool = False


def _coordinates(block, axes):
    return np.column_stack([getattr(block, axis)[:, -1] for axis in axes])


def _grid_chunks(k):
    width = 2*k + 1
    for start in range(0, width*width, 8192):
        index = np.arange(start, min(start+8192, width*width))
        yield index % width - k, index // width - k


def _pupil_weight(map_pupil, target, center_cosines, inverse, n, intensity):
    pupil = (target-center_cosines) @ inverse
    for _ in range(16):
        lm, clear = map_pupil(*pupil.T)
        error = target-lm
        active = np.all(np.isfinite(error), axis=1) & (np.abs(error).max(axis=1) > 1e-11)
        if not np.any(active):
            break
        pupil[active] += error[active] @ inverse
    else:
        if np.any(active & clear & (np.hypot(*pupil.T) <= 1)):
            raise NotImplementedError("image-cosine grid could not be inverted inside the clear pupil")
        clear &= ~active
    r = np.hypot(*pupil[clear].T)
    return np.sum(intensity(*pupil[clear].T) * (1-np.cos(np.pi*np.clip(n*(1-r), 0., 1.)))*.5)


def _area(system, hx, hy, n, freeze_apertures):
    if system.items[-1].surface.curvature or system.items[-1].type != "STANDARD":
        raise NotImplementedError("relative illumination requires a planar image surface")
    chief = trace(system, 0., 0., hx, hy)
    if chief.error[0]:
        raise ValueError("chief ray did not reach the image surface")
    origin = _coordinates(chief, "xyz")[0]
    z_exit = system.primary_system().exit_pupil()[0]
    sign = system.items[-1].sign
    radius = np.linalg.norm(origin - np.array([0., 0., z_exit]))
    if not np.isfinite(radius) or radius == 0:
        raise NotImplementedError("relative illumination requires a finite nonzero exit pupil distance")
    branch = np.sign(z_exit / sign)

    def map_pupil(px, py):
        block = trace(system, px, py, hx, hy)
        delta = _coordinates(block, "xyz") - origin
        direction = _coordinates(block, "lmn") * sign
        dot = -np.sum(delta*direction, axis=1)
        with np.errstate(invalid="ignore"):
            distance = dot + branch*np.sqrt(dot*dot + radius*radius - np.sum(delta*delta, axis=1))
        lm = (delta[:, :2] + distance[:, None]*direction[:, :2])*(branch/radius)
        clear = (block.error == 0) & (block.vig == 0) & np.all(np.isfinite(lm), axis=1)
        if freeze_apertures:
            for j, item in enumerate(system.items):
                if j != system.stop and not item.surface.aperture_code and item.semi:
                    clear &= np.hypot(block.x[:, j], block.y[:, j]) <= item.semi + 1e-12
        return lm, clear

    # 截边阶跃显示先在固定下限的粗网格找包围盒，再向外扩 1%。
    k = max(7, n//2 - 1)
    lo, hi = np.full(2, np.inf), np.full(2, -np.inf)
    for ix, iy in _grid_chunks(k):
        inside = ix*ix + iy*iy <= k*k
        if not np.any(inside):
            continue
        lm, clear = map_pupil(ix[inside]/k, iy[inside]/k)
        if np.any(clear):
            lo = np.minimum(lo, lm[clear].min(axis=0))
            hi = np.maximum(hi, lm[clear].max(axis=0))
    if np.any(hi <= lo):
        return 0.
    center, half = (lo+hi)*.5, (hi-lo)*.505
    offset = 1e-4
    neighbors, _ = map_pupil([0., offset, 0.], [0., 0., offset])
    try:
        inverse = np.linalg.inv((neighbors[1:]-neighbors[0])/offset)
    except np.linalg.LinAlgError as exc:
        raise NotImplementedError("singular image-cosine mapping at the chief ray") from exc
    total = 0.
    for ix, iy in _grid_chunks(n):
        target = center + np.column_stack((ix, iy)) * (half/n)
        total += _pupil_weight(map_pupil, target, neighbors[0], inverse, n, system.pupil_weight)
    return float(total * np.prod(half) / (n*n))


def _illumination_system(lens, wave, remove_vignetting):
    require_focal(lens)
    freeze = bool(remove_vignetting and np.any(lens.vignetting))
    clean = replace(lens, vignetting=[]) if freeze else lens
    _, systems = selection(clean, 0, lens.primary_wave if wave is None else wave)
    if len(systems) != 1:
        raise ValueError("select one wavelength for relative illumination")
    system, = systems.values()
    if system.has_pose:
        raise NotImplementedError("relative illumination on posed systems requires an off-axis exit pupil reference sphere")
    return system, freeze


def relative_illumination(lens, *, wave=None, density=10, intervals=20, scan="+y", remove_vignetting=True,
                          polarization=False):
    """返回单色扫描的场值、相对最亮场的照度、等效 F 数及投影立体角。默认使用主波长。

    共轴系统的像方余弦网格经参考球校正、孔径遮挡与光瞳边缘升余弦加权。边缘逆映射的剩余误差未完全对账。
    """
    if polarization:
        raise NotImplementedError("polarization-weighted relative illumination is unavailable")
    intervals = operator.index(intervals)
    if intervals < 1 or scan not in ("+x", "-x", "+y", "-y"):
        raise ValueError("invalid field scan")
    density = min(50, max(5, operator.index(density)))
    system, freeze = _illumination_system(lens, wave, remove_vignetting)
    h = np.arange(intervals+1)/intervals * (1 if scan[0] == "+" else -1)
    axis = int(scan[1] == "y")
    area = np.array([_area(system, 0. if axis else v, v if axis else 0., density, freeze) for v in h])
    maximum = area.max()
    f = np.sqrt(np.divide(np.pi, area, out=np.zeros_like(area), where=area > 0))*.5
    return Illumination(h*system._field_scale()[axis], area/maximum if maximum else area.copy(), f, area)


def _operand_area(request):
    field, pol = request.data[:2]
    if pol not in (0., 1.) or not field.is_integer():
        raise ValueError("invalid field or polarization flag")
    if pol:
        raise NotImplementedError("polarization-weighted relative illumination is unavailable")
    system, freeze = _illumination_system(request.lens, request.wave(request.int2), True)
    hx, hy = field_xy(system, int(field))
    n = max(3, request.int1)
    return system, n, freeze, _area(system, hx, hy, n, freeze)


@register("RELI", reconciled=False, summary="相对轴上照度；Int1 密度、Int2 波长、Data1 场号、Data2 偏振")
def _reli(request):
    system, density, freeze, area = _operand_area(request)
    reference = _area(system, 0., 0., density, freeze)
    return area/reference if reference else 0.


@register("EFNO", reconciled=False, summary="等效 F 数；Int1 密度、Int2 波长、Data1 场号、Data2 偏振")
def _efno(request):
    _, _, _, area = _operand_area(request)
    return .5*np.sqrt(np.pi/area) if area else 0.
