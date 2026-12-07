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
    for item in system.items:
        if getattr(item.shape, "real_paraxial_step", False):
            raise NotImplementedError(f"surface {item.index} ({item.type}) requires finite-height paraxial transfer")


def require_focal(lens):
    if lens.afocal_unit:
        raise NotImplementedError("afocal image-space analysis units are unsupported")


def require_uniform_pupil(lens):
    if lens.apodization != "Uniform":
        raise NotImplementedError("apodized pupil sampling is unsupported")


def numbers(selected, count, label):
    selected = operator.index(selected)
    if not 0 <= selected <= count:
        raise ValueError(f"{label} must be between 0 and {count}")
    return (selected,) if selected else range(1, count + 1)


def field_xy(system, field):
    if not 1 <= field <= len(system.lens.fields):
        raise ValueError("field number out of range")
    sx, sy = system._field_scale()
    x, y, _ = system.lens.fields[field - 1]
    return x / (sx or 1), y / (sy or 1)


def selection(lens, field, wave):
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
    ok = (block.error == 0) | (np.abs(block.error) > surface)
    if check_apertures:
        ok &= (block.vig == 0) | (block.vig > surface)
    return ok
