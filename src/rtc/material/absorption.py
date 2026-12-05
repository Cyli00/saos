"""目录内部透过率与光线在介质内的有符号传播距离（mm）。"""

import numpy as np

from .agf import Glass
from .table import Table


def internal_transmission(glass: Glass | Table, wavelength_um, distance_mm):
    """由 AGF 的 IT 表或 ZTG 的吸收系数样条求指定波长、路径长度的强度透过率。"""
    distance = np.asarray(distance_mm)
    if not np.all(np.isfinite(distance)) or not np.isfinite(wavelength_um) or wavelength_um <= 0:
        raise ValueError("invalid internal transmission wavelength or distance")
    if isinstance(glass, Table):
        return glass.transmission(wavelength_um, distance)
    if not glass.it:
        return np.ones_like(distance, dtype=float)
    wave, trans, thick = np.asarray(glass.it).T
    if np.any(thick <= 0) or np.any((trans < 0) | (trans > 1)):
        raise ValueError(f"{glass.name}: invalid IT table")
    hi = int(np.searchsorted(wave, wavelength_um))
    if hi == 0 or hi == len(wave):
        i = min(hi, len(wave) - 1)
        return trans[i] ** (distance / thick[i])
    lo = hi - 1
    upper = trans[hi] ** (thick[lo] / thick[hi])
    fraction = (wavelength_um - wave[lo]) / (wave[hi] - wave[lo])
    transmission = trans[lo] + fraction * (upper - trans[lo])
    return transmission ** (distance / thick[lo])
