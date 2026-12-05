"""几何分析共用的视场、波长和逐面有效光线选择。"""

from __future__ import annotations

import operator

import numpy as np

from ..system import OpticalSystem


def numbers(selected, count, label):
    """0 选全部，其余按 OpticStudio 从 1 起的编号选择。"""
    selected = operator.index(selected)
    if not 0 <= selected <= count:
        raise ValueError(f"{label} must be between 0 and {count}")
    return (selected,) if selected else range(1, count + 1)


def selection(lens, field, wave):
    """返回所选结构下的 (编号, Hx, Hy) 和按编号排列的单波长系统。"""
    if lens.units.upper() != "MM":
        raise NotImplementedError("geometric analyses require mm lens units")
    primary = OpticalSystem(lens)
    configured = primary.lens
    sx, sy = primary._field_scale()
    fields = [(i, configured.fields[i - 1][0] / (sx or 1), configured.fields[i - 1][1] / (sy or 1))
              for i in numbers(field, len(configured.fields), "field")]
    waves = configured.active_wavelengths
    systems = {i: primary if i == configured.primary_wave else OpticalSystem(lens, waves[i - 1][0], primary=primary)
               for i in numbers(wave, len(waves), "wavelength")}
    return fields, systems


def reaches(block, surface, check_apertures=True):
    """到指定面为止的有效光线掩码。"""
    ok = (block.error == 0) | (np.abs(block.error) > surface)
    if check_apertures:
        ok &= (block.vig == 0) | (block.vig > surface)
    return ok
