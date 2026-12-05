"""几何分析共用的视场、波长和逐面有效光线选择。"""

from __future__ import annotations

import operator

import numpy as np

from .. import grin
from ..system import OpticalSystem


def require_homogeneous_media(items, analysis):
    for item in items:
        if item.type in grin.KINDS:
            raise NotImplementedError(f"{analysis} through a gradient-index medium at surface {item.index} ({item.type})")


def require_scalar_paraxial(system):
    """要求每个面的近轴传递可由两个独立子午截面表达。"""
    for item in system.items:
        if getattr(item.shape, "real_paraxial_step", False):
            raise NotImplementedError(f"surface {item.index} ({item.type}) requires finite-height paraxial transfer")


def require_focal(lens):
    """要求像面数据以长度表示。FTYP 的第七个数为无焦像空间开关。"""
    if lens.afocal_unit:
        raise NotImplementedError("afocal image-space analysis units are unsupported")


def require_uniform_pupil(lens):
    """要求均匀瞳照明；切趾会改变采样密度或光线权重。"""
    if lens.apodization != "Uniform":
        raise NotImplementedError("apodized pupil sampling is unsupported")


def numbers(selected, count, label):
    """0 选全部，其余按 OpticStudio 从 1 起的编号选择。"""
    selected = operator.index(selected)
    if not 0 <= selected <= count:
        raise ValueError(f"{label} must be between 0 and {count}")
    return (selected,) if selected else range(1, count + 1)


def field_xy(system, field):
    """视场编号换算为归一化坐标。"""
    if not 1 <= field <= len(system.lens.fields):
        raise ValueError("field number out of range")
    sx, sy = system._field_scale()
    x, y, _ = system.lens.fields[field - 1]
    return x / (sx or 1), y / (sy or 1)


def selection(lens, field, wave):
    """返回所选结构下的 (编号, Hx, Hy) 和按编号排列的单波长系统。"""
    if lens.units.upper() != "MM":
        raise NotImplementedError("geometric analyses require mm lens units")
    primary = OpticalSystem(lens)
    configured = primary.lens
    fields = [(i, *field_xy(primary, i))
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
