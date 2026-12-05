"""单频衍射 MTF：沿剪切方向分开两半圆瞳，在重叠域按复合 Boole 公式积分。"""

from functools import lru_cache

import numpy as np

from ..analysis.diffraction import mtf
from ..analysis.energy import geometric_cutoff
from ..analysis.sampling import field_xy
from ..analysis.wavefront import wavefront_rays
from ..trace import trace


@lru_cache(maxsize=32)
def _rule(n):
    nodes = np.linspace(-1., 1., n + 1)
    weights = np.full(n + 1, 32.)
    weights[::2] = 12.
    weights[::4] = 14.
    weights[[0, -1]] = 7.
    return nodes, weights


def _samples(shift, columns, rows, axis):
    along, weights = _rule(columns)
    across, cross_weights = _rule(rows)
    height = np.sqrt(np.maximum(0., 1 - (shift + (1 - shift) * abs(along))**2))
    lateral = height[:, None] * across
    longitudinal = np.broadcast_to((1 - shift) * along[:, None], lateral.shape)
    if axis == 0:
        x, y = longitudinal, lateral
    else:
        x, y = lateral, longitudinal
    norm = weights @ np.sqrt(np.maximum(0., 1 - along**2))
    dose = np.outer(weights * height * (1 - shift) / norm, cross_weights / cross_weights.sum())
    inside = dose > 0
    return x[inside], y[inside], dose[inside]


def _transfer(system, hx, hy, shift, columns, rows, axis, primary):
    if shift >= 1:
        return 0.j, 0.
    x, y, weight = _samples(shift, columns, rows, axis)
    dx, dy = (shift, 0.) if axis == 0 else (0., shift)
    transfer, largest = 0.j, 0.
    for i in range(0, len(x), 2048):
        xx, yy, dose = x[i:i+2048], y[i:i+2048], weight[i:i+2048]
        if shift == 0:
            rays = trace(system, xx, yy, hx, hy)
            transfer += dose @ ((rays.error == 0) & (rays.vig == 0))
            continue
        phase = wavefront_rays(system, np.r_[xx-dx, xx+dx], np.r_[yy-dy, yy+dy], hx, hy,
                               primary=primary, experimental=True)
        finite = np.isfinite(phase)
        if not finite.all():
            missing_x = np.r_[xx-dx, xx+dx][~finite]
            missing_y = np.r_[yy-dy, yy+dy][~finite]
            missing = wavefront_rays(system, missing_x, missing_y, hx, hy, primary=primary,
                                     experimental=True, ignore_apertures=True)
            largest = max(largest, np.max(np.abs(missing[np.isfinite(missing)]), initial=0.))
        largest = max(largest, np.max(np.abs(phase[finite]), initial=0.))
        a, b = np.split(phase, 2)
        mask = np.isfinite(a) & np.isfinite(b)
        transfer += dose[mask] @ np.exp(2j*np.pi*(b[mask]-a[mask]))
    return transfer, largest


def _raw_span(system, hx, hy, primary):
    angle = np.arange(32) * (np.pi/16) + np.arctan2(hy, hx)
    rho = np.linspace(0., 1., 17)[:, None]
    phase = wavefront_rays(system, (rho*np.cos(angle)).ravel(), (rho*np.sin(angle)).ravel(), hx, hy,
                           primary=primary, experimental=True, ignore_apertures=True)
    return np.nanmax(phase) - np.nanmin(phase)


def diffraction_axes(source, field, frequency, sampling, *, wave=0):
    """稀疏衍射 MTF 的弧矢、子午两值；频率为 cycles/mm，wave=0 为复色，sampling 为 1–6。"""
    lens = source.lens_view()
    if lens.afocal_unit or lens.apodization != "Uniform":
        raise NotImplementedError("sparse diffraction MTF requires a focal system and uniform incident pupil")
    if not isinstance(sampling, (int, np.integer)) or not 1 <= sampling <= 6 or not np.isfinite(frequency) or frequency < 0:
        raise ValueError("expected sampling 1 through 6 and a nonnegative finite spatial frequency")
    if not isinstance(wave, (int, np.integer)) or not 0 <= wave <= len(lens.active_wavelengths):
        raise ValueError("invalid wavelength number")
    hx, hy = field_xy(source.system(lens.primary_wave), field)
    columns = 2**(sampling + 2)
    rows = max(16, columns)
    clear_centered = hx == 0 and not any(
        s.before or s.after or s.type == "COORDBRK" or s.aperture_code or s.mirror
        for s in lens.surfaces)
    tangent_rows = 2*rows if clear_centered else rows
    wavelengths = []
    for w, (_, weight) in enumerate(lens.active_wavelengths, 1):
        if (wave and w != wave) or (not wave and not weight):
            continue
        system = source.system(w)
        weight = 1. if wave else weight
        wavelengths.append((system, weight))
    if not wavelengths:
        raise ValueError("at least one wavelength with positive weight is required")
    if frequency == 0:
        return np.ones(2)
    largest = np.zeros(2)
    flux = 0.
    otf = np.zeros(2, dtype=complex)
    for system, weight in wavelengths:
        dc, _ = _transfer(system, hx, hy, 0., columns, tangent_rows, 1, not wave)
        flux += weight * dc.real
        cutoff = geometric_cutoff(system, hx, hy)
        for axis, nr in enumerate((rows, tangent_rows)):
            transfer, peak = _transfer(system, hx, hy, frequency/cutoff[axis], columns, nr, axis, not wave)
            largest[axis] = max(largest[axis], peak)
            otf[axis] += weight * transfer
    if not np.isfinite(flux) or flux <= 0:
        raise ValueError("empty polychromatic pupil in sparse diffraction MTF")
    values = abs(otf)/flux
    fallback = largest > columns
    if np.any(fallback):
        size = 16 << sampling
        if size == 32 and max(_raw_span(system, hx, hy, not wave) for system, _ in wavelengths) > 75/7:
            size = 64
        result = mtf(wavelengths, hx, hy, [frequency], size, True, polychromatic=not wave)
        values[fallback] = np.array([result["sagittal"][0], result["tangential"][0]])[fallback]
    return values
