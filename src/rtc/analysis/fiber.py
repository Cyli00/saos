"""单模光纤的高斯模式重叠。数值孔径取 1/e² 强度半角的 n sin θ。"""

from __future__ import annotations

import operator
from copy import copy
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..registry import register
from .fiber_plate import fiber_system
from .sampling import require_homogeneous_media


@dataclass(frozen=True)
class FiberCoupling:
    """系统收集的功率比例、接收模式效率、总功率耦合率，以及相对于源总功率的复振幅。"""

    system_efficiency: float
    receiver_efficiency: float
    coupling: float
    amplitude: complex


@dataclass(frozen=True)
class FiberSettings:
    """场号、单边网格点数、两轴 NA、光纤对齐、旋转（度）及接收器位移（mm）。"""

    field: int
    sampling: int
    source_na: tuple[float, float]
    receiver_na: tuple[float, float]
    ignore_source: bool
    polarization: bool
    align_source: bool
    align_receiver: bool
    source_angles: tuple[float, float]
    receiver_tilt: tuple[float, float]
    receiver_decenter: tuple[float, float, float]


def _components(value, length, name):
    vector = np.asarray(value, dtype=float)
    if vector.shape != (length,) or not np.isfinite(vector).all():
        raise ValueError(f"{name} requires {length} finite components")
    return tuple(float(v) for v in vector)


def _na(value):
    a = _components((value, value) if np.isscalar(value) else value, 2, "numerical aperture")
    if min(a) <= 0:
        raise ValueError("fiber numerical apertures must be positive")
    return a


def na_from_mode_field(wavelength_um, diameter_mm, *, index=1.):
    """由腰面 1/e² 强度直径（mm）换算光纤 NA。波长为真空 µm，可分别传入两轴的直径。"""
    diameter = np.asarray(diameter_mm, dtype=float)
    if (diameter.ndim > 1 or not np.isfinite(diameter).all() or np.any(diameter <= 0)
            or not np.isfinite([wavelength_um, index]).all() or min(wavelength_um, index) <= 0):
        raise ValueError("require positive finite wavelength, mode field diameters and index")
    return index / np.hypot(1., np.pi * index * diameter / (.002 * wavelength_um))


def fiber_coupling(system, *, wave=0, sampling=64, field=1, source_na=.1, receiver_na=.1, ignore_source=False,
                   polarization=False, method="huygens", align_source=False, align_receiver=False,
                   source_angles=(0., 0.), receiver_tilt=(0., 0.), receiver_decenter=(0., 0., 0.)):
    """按所选光瞳采样计算当前波长的单模耦合。NA 可为标量或一对 x/y 值，method 取 fast 或 huygens。
    ignore_source 时分母为入瞳总功率；使用源光纤时分母为源的全部辐射功率。"""
    if isinstance(system, (Path, str)):
        system = fiber_system(system, wave)
    elif wave:
        raise ValueError("wave selects a wavelength only for a native lens file")
    require_homogeneous_media(system.items, "fiber coupling")
    if (system.finite_object and system.lens.aperture_type == "EPD" and system.lens.field_type == "ANGLE"
            and system.lens.ray_aiming == 0 and not system.allow_unverified):
        system = copy(system)
        system.allow_unverified = True
    sampling, field = operator.index(sampling), operator.index(field)
    if sampling not in (32, 64, 128, 256) or not 1 <= field <= len(system.lens.fields):
        raise ValueError("expected sampling 32, 64, 128 or 256 and a valid field number")
    settings = FiberSettings(field, sampling, _na(source_na), _na(receiver_na), ignore_source, polarization,
                             align_source, align_receiver, _components(source_angles, 2, "source angles"),
                             _components(receiver_tilt, 2, "receiver tilt"), _components(receiver_decenter, 3, "receiver decenter"))
    if system.lens.units != "MM":
        raise NotImplementedError("fiber coupling requires millimetre lens units")
    if max(settings.source_na) >= 1. or max(settings.receiver_na) >= abs(system.n_before(len(system.items)-1)):
        raise ValueError("fiber NA must be smaller than the index of its medium")
    if method == "fast":
        from .fiber_fast import evaluate
    elif method == "huygens":
        if abs(system.n_before(len(system.items)-1)) != 1.:
            raise NotImplementedError("Huygens fiber coupling with an immersed receiver")
        from .fiber_huygens import evaluate
    else:
        raise ValueError("expected fast or huygens integration")
    return evaluate(system, settings)


@register("FICL", reconciled=True, summary="Single mode fiber power or complex amplitude (fast or Huygens integral)")
def _ficl(request):
    field, ignore, source, receiver, data, pol = request.data
    if not np.isfinite(request.data).all():
        raise ValueError("FICL requires finite arguments")
    sample = max(1, request.int1)
    if sample > 4:
        raise NotImplementedError("FICL sampling above 256 by 256 is unsupported")
    data = min(5, max(0, int(np.floor(data + .5))))
    wave = min(max(1, request.int2), len(request.lens.active_wavelengths)) if request.int2 else 0
    field = min(max(1, int(field)), len(request.lens.fields))
    result = fiber_coupling(request.system(wave), field=field, sampling=16 << sample,
                            source_na=source if source > 0 else .1, receiver_na=receiver if receiver > 0 else .1,
                            ignore_source=bool(ignore), method="huygens" if data % 2 else "fast", polarization=bool(pol))
    if data < 2:
        return result.coupling
    return result.amplitude.real if data < 4 else result.amplitude.imag


@register("FICP", summary="POP fiber overlap from a propagated field and receiver settings")
def _ficp(request):
    """源的 pop_fiber_inputs(surface, wave, field) 应解析保存的 POP 设置，返回终面场与接收模，关闭耦合时返回 None。
    原始的零值选择保留给源，以便其选择 POP 保存的面、波长与视场。"""
    from .pop_fiber import pop_fiber_overlap

    data, field = request.data[:2]
    if not np.isfinite([data, field]).all():
        raise ValueError("FICP requires finite arguments")
    column = min(6, max(0, int(np.floor(data + .5))))
    provider = getattr(request.source, "pop_fiber_inputs", None)
    if provider is None:
        from ..pop.operands import propagated_ficp

        return propagated_ficp(request, field, column)
    inputs = provider(request.int1, request.int2, int(field))
    return 0. if inputs is None else pop_fiber_overlap(*inputs).operand(column)
