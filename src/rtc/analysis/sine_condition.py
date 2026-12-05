"""Welford 定义的正弦条件偏差（OSCD），量纲为一。"""

from copy import copy
from dataclasses import replace

import numpy as np

from ..registry import register
from ..system import OpticalSystem, paraxial_rays
from ..trace import RayBlock, trace


def _axial_crossing(ray: RayBlock) -> float:
    sine = ray.m[0, -1]
    if ray.error[0] or not np.isfinite(sine) or sine == 0:
        raise ValueError("ray does not have a finite axial intersection")
    return float(ray.z[0, -1] - ray.y[0, -1] * ray.n[0, -1] / sine)


def sine_condition(system: OpticalSystem, zone: float = 0.0) -> float:
    """返回给定波长的正弦条件偏差。零瞳带按 Welford 定义，用实际与近轴焦点到出瞳的距离修正正弦比。

    已对账的是无穷远物体、关闭光线瞄准的同轴系统。非零瞳带对应 Shack 的实光线定义。
    """
    if not np.isfinite(zone) or abs(zone) > 1:
        raise ValueError("OSCD pupil coordinate must be finite and in [-1, 1]")
    if zone != 0:
        raise NotImplementedError("OSCD with a nonzero zone uses the unreconciled Shack method")
    if system.finite_object or system.lens.ray_aiming:
        raise NotImplementedError("OSCD requires an infinite object and ray aiming off")
    if any(item.shape.kind not in {"STANDARD", "EVENASPH"} for item in system.items):
        raise NotImplementedError("OSCD requires supported rotationally symmetric surfaces")

    # OSCD 按所选波长重算入瞳，保留当前结构与系统上已生效的面数据。
    optical = copy(system)
    optical.lens = replace(system.lens, wavelengths=[(system.wavelength, 1.0)], primary_wave=1)
    radius = optical.pupil_radius()
    marginal = trace(optical, 0.0, 1.0)
    real_focus = _axial_crossing(marginal)
    height, _, slope = paraxial_rays(optical.items, radius, 0.0, optical.n_before(0))[-1]
    if not radius or not slope:
        raise ValueError("OSCD requires a finite paraxial axial focus and a nonzero pupil")
    paraxial_focus = -height / slope

    # 出瞳由无渐晕的 0.01° 实主光线确定，微小的瞳位差在正弦比中仍可测出。
    optical.lens = replace(optical.lens, fields=[(0.0, 0.01, 1.0)], field_type="ANGLE", vignetting=[])
    exit_pupil = _axial_crossing(trace(optical, 0.0, 0.0, 0.0, 1.0))
    if real_focus == exit_pupil:
        raise ValueError("OSCD is undefined when marginal focus coincides with the exit pupil")
    pupil_fraction = marginal.y[0, 0] / radius
    sine_ratio = slope * pupil_fraction / marginal.m[0, -1]
    return float(sine_ratio * (paraxial_focus - exit_pupil) / (real_focus - exit_pupil) - 1)


@register("OSCD", summary="正弦条件偏差；Int2 波长，Data1=0 用已对账的 Welford 定义；非零瞳带待对账", reconciled=False)
def _oscd(request):
    if request.int1:
        raise ValueError("OSCD Int1 is unused")
    return sine_condition(request.system(request.int2), request.data[0])
