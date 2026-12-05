"""两条近轴光线在指定子午截面内传播的高斯光束。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from ..registry import register
from ..system import OpticalSystem
from .gaussian_nsc import _defining_ray, _native_system
from .sampling import require_homogeneous_media, require_scalar_paraxial


@dataclass(frozen=True)
class GaussianBeam:
    """指定面出射侧的束宽、束腰半径、腰至面距离、相位曲率半径、发散半角及瑞利长度。长度取镜头单位，角度取弧度。"""

    surface: int
    size: float
    waist: float
    position: float
    radius: float
    divergence: float
    rayleigh: float


def _parameters(surface, h, u, g, v, scale, wavelength):
    slope = math.hypot(u, v)
    size = math.hypot(h, g)
    waist = abs(h * v - g * u) / slope
    position = (h * u + g * v) / slope ** 2
    slope = wavelength / (math.pi * waist)
    rayleigh = waist / slope
    radius = position + rayleigh ** 2 / position if position else math.inf
    return GaussianBeam(surface, scale * size, scale * waist, position, radius, scale * math.atan(slope), rayleigh)


def paraxial_gaussian(system: OpticalSystem | Path | str, waist=.05, waist_distance=0., m2=1., axis="y", *, wave=0):
    """返回从第 1 面至像面的高斯光束。waist 是输入基模束腰半径，waist_distance 从第 1 面向右为正。
    传 OpticalSystem 时用其工作波长；传原生文件路径时 wave 是波长编号，0 取主波长，支持混合镜头的轴向玻璃平板组。
    M² 放大基模的半径和发散角。x、y 两个截面分别传递，孔径不截光。需要有限高度实光线传递的面会报错。
    """
    if axis not in ("x", "y") or not all(map(math.isfinite, (waist, waist_distance, m2))) or waist <= 0 or m2 < 1:
        raise ValueError("require axis x or y, a positive embedded waist, a finite distance and M² >= 1")
    plates = {}
    if isinstance(system, (str, Path)):
        system, plates = _native_system(system, wave)
    elif any(it.type == "NONSEQCO" for it in system.items):
        raise NotImplementedError("Gaussian NSC propagation requires the native file with all object parameters")
    elif wave:
        raise ValueError("wave selects a wavelength only for a native lens file")
    if system.lens.units != "MM":
        raise NotImplementedError("Gaussian propagation requires millimetre lens units")
    require_homogeneous_media(system.items, "paraxial Gaussian beam propagation")
    require_scalar_paraxial(system)
    slope = system.wavelength * .001 / (math.pi * waist)
    tangent = _defining_ray(system, plates, waist, 0., axis)
    divergent = _defining_ray(system, plates, -waist_distance * slope, slope, axis)
    return tuple(_parameters(it.index, h, u, g, v, math.sqrt(m2), system.wavelength * .001 / abs(it.n_after))
                 for it, (h, _, u), (g, _, v) in zip(system.items, tangent, divergent, strict=True))


def _operand(req, field):
    system = req.system(req.int2)
    axis, waist, distance, m2 = req.data[:4]
    if not all(map(math.isfinite, (axis, waist, distance, m2))):
        raise ValueError("Gaussian beam parameters must be finite")
    surface = req.int1
    if not 0 <= surface <= len(system.items):
        raise ValueError("Gaussian beam surface out of range")
    waist, m2 = abs(waist), max(1., m2)
    if not waist:
        row = GaussianBeam(surface, 0., 0., distance, math.inf, 0., 0.)
    elif surface == 0:
        slope = system.wavelength * .001 / (math.pi * waist)
        object_span = system.object_thickness if system.finite_object else distance
        row = _parameters(0, waist, 0., -(object_span + distance) * slope, slope, math.sqrt(m2), system.wavelength * .001)
    else:
        row = paraxial_gaussian(system, waist, distance, m2, "x" if axis else "y")[surface - 1]
    value = getattr(row, field)
    return 1e10 if math.isinf(value) else value


for _op, _field in {"GBPS": "size", "GBPW": "waist", "GBPP": "position", "GBPR": "radius",
                    "GBPD": "divergence", "GBPZ": "rayleigh"}.items():
    register(_op, summary=f"Paraxial Gaussian beam {_field}", reconciled=True)(partial(_operand, field=_field))
