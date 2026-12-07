from __future__ import annotations

from dataclasses import replace

import numpy as np

from .. import seidel
from ..registry import register
from ..system import OpticalSystem
from ..trace import trace
from .sampling import require_focal, selection
from .spot import working_f_numbers


def _focus(system, zone):
    require_focal(system.lens)
    zone = np.asarray(zone, dtype=float)
    if np.any(~np.isfinite(zone)) or np.any((zone < 0) | (zone > 1)):
        raise ValueError("pupil zone must be in [0, 1]")
    if zone.ndim == 0 and zone == 0:
        h, u, _ = seidel.paraxial(system)[0][-1]
        if u == 0:
            raise ValueError("paraxial ray does not approach the axis")
        return -h / u
    rays = trace(system, np.zeros_like(zone), zone, 0., 0.)
    if np.any(rays.error) or np.any(rays.m[:, -1] == 0):
        raise ValueError("marginal ray has no axial focus")
    values = rays.z[:, -1] - rays.y[:, -1] * rays.n[:, -1] / rays.m[:, -1]
    return float(values[0]) if zone.ndim == 0 else values


def longitudinal_aberration(lens):
    _, systems = selection(lens, 0, 0)
    pupil = np.arange(101)/100.
    return pupil, {w: _focus(s, np.maximum(pupil, .005)) for w, s in systems.items()}


def chromatic_focal_shift(lens):
    primary = OpticalSystem(lens)
    waves = [um for um, _ in primary.lens.active_wavelengths]
    um = np.linspace(min(waves), max(waves), 121)
    ref = _focus(primary, 0.)
    return um, np.array([_focus(OpticalSystem(lens, v, primary=primary), 0.)-ref for v in um])


def lateral_color(lens, *, all_wavelengths=False, real=True, show_airy=True):
    require_focal(lens)
    _, systems = selection(lens, 0, 0)
    field = np.arange(101)/100.
    positions = {}
    for w, s in systems.items():
        if real:
            b = trace(s, 0., 0., 0., field)
            positions[w] = np.where(b.error == 0, b.y[:, -1], np.nan)
        else:
            positions[w] = np.array([seidel.paraxial(s, v)[1][-1][0] for v in field])
    if all_wavelengths:
        shifts = {w: 1000*(p-positions[lens.primary_wave]) for w, p in positions.items()}
    else:
        order = sorted(systems, key=lambda w: systems[w].wavelength)
        shifts = 1000*(positions[order[-1]]-positions[order[0]])
    airy = None
    if show_airy:
        fixed = replace(lens, vignetting=lens.vignetting[:1]*len(lens.fields))
        primary = OpticalSystem(fixed)
        airy = 1.22*primary.wavelength*np.array([working_f_numbers(primary, 0., h)[1] for h in field])
    return field, shifts, airy


@register("LONA", summary="纵向像差（mm）；Int1 波长，Data1 瞳带（0 近轴）", reconciled=True)
def _lona(request):
    if request.int2:
        raise ValueError("Int2 is unused")
    return _focus(request.system(request.int1), request.data[0])


@register("AXCL", summary="轴向色差（mm）；Int1/2 波长，Data1 瞳带", reconciled=True)
def _axcl(request):
    zone = request.data[0]
    return _focus(request.system(request.int2), zone) - _focus(request.system(request.int1), zone)


@register("SPCH", summary="实光线与近轴的轴向色差之差（mm）；Int1/2 波长，Data1 瞳带", reconciled=True)
def _spch(request):
    return _axcl(request) - (_focus(request.system(request.int2), 0.) - _focus(request.system(request.int1), 0.))


@register("LACL", summary="最大视场的近轴垂轴色差（mm）；Int1/2 波长", reconciled=True)
def _lacl(request):
    require_focal(request.lens)
    return seidel.paraxial(request.system(request.int2))[1][-1][0] - seidel.paraxial(request.system(request.int1))[1][-1][0]
