"""轴上光瞳中心的光焦度图数据（POWF、POWP）。"""

import numpy as np

from ..registry import register
from ..system import OpticalSystem, paraxial_rays
from ..trace import trace


def power_map_value(system: OpticalSystem, surface: int, hx=0., hy=0., px=0., py=0., *, data=0) -> float:
    """返回指定面折射或反射后的光焦度（Data 0–8，D）或焦距（Data 9–17，mm）。

    已对账范围是无穷远物体在同轴系统光瞳中心的轴上取样。此处各方向的焦距相等，
    柱镜、散光项为零。实边缘光线的焦距从该面沿光线方向量到光轴，再换算到近轴主平面。
    """
    if not np.isfinite(data) or data != int(data) or not 0 <= data <= 17:
        raise ValueError("power map data selector must be an integer in [0, 17]")
    if not np.all(np.isfinite([hx, hy, px, py])):
        raise ValueError("power map field and pupil coordinates must be finite")
    if any((hx, hy, px, py)):
        raise NotImplementedError("off-axis field or pupil power map samples are unreconciled")
    if system.lens.units.upper() != "MM" or system.finite_object or system.lens.ray_aiming:
        raise NotImplementedError("power maps require mm units, an infinite object and ray aiming off")
    if np.any(system.vignetting_factors(0., 0.)):
        raise NotImplementedError("power maps with on-axis pupil vignetting factors are unreconciled")
    if surface == 0:
        raise NotImplementedError("power maps require an explicit surface number")
    k = [item.index for item in system.items].index(surface)
    items = system.items[:k + 1]
    if any(item.shape.kind not in {"STANDARD", "EVENASPH"} for item in items):
        raise NotImplementedError("power maps require supported rotationally symmetric surfaces")
    height, _, slope = paraxial_rays(items, 1., 0., system.n_before(0))[-1]
    # 0.02 是三个处方的首个有光焦度面上反解并在后续各面回放的归一化瞳半径。
    ring = trace(system, 0., .02)
    sine, y = ring.m[0, k], ring.y[0, k]
    if not slope or not sine or not np.isfinite([height, slope, y, sine]).all():
        raise ValueError("selected surface has no finite axial power map focus")
    efl = (height - 1.) / slope - y / sine
    if efl == 0:
        raise ValueError("selected surface has zero effective focal length")
    if data % 9 in (1, 8):
        return 0.
    return float(efl if data >= 9 else 1000. / efl)


@register("POWF", summary="功率场图；Int1/2 面、波长，Data1–3 为 Hx、Hy、数据项（已核轴上）", reconciled=False)
def _powf(request):
    hx, hy, selector = request.data[:3]
    return power_map_value(request.system(request.int2), request.int1, hx, hy, data=selector)


@register("POWP", summary="功率瞳图；Int1/2 面、波长，Data1–5 为 Hx、Hy、Px、Py、数据项（已核轴上瞳心）", reconciled=False)
def _powp(request):
    hx, hy, px, py, selector = request.data[:5]
    return power_map_value(request.system(request.int2), request.int1, hx, hy, px, py, data=selector)
