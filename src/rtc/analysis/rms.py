"""波前 RMS 评价函数，支持高斯环或矩形网格的单色及复色积分。"""

import numpy as np
from scipy.special import roots_legendre

from ..registry import register
from ..trace import trace
from .wavefront import centroid_residual, wavefront_rays


def _pupil(n, gaussian):
    if gaussian:
        nodes, weights = roots_legendre(n)
        radius = np.sqrt((nodes+1)/2)[:, None]
        angle = np.pi/2 - (np.arange(2*n) + .5) * (np.pi/n)
        return (radius*np.cos(angle)).ravel(), (radius*np.sin(angle)).ravel(), np.repeat(weights, 2*n)
    axis = (np.arange(2*n) - n + .5) / n
    x, y = np.meshgrid(axis, axis)
    ok = np.hypot(x, y) <= 1.
    return x[ok], y[ok], np.ones(ok.sum())


def rms(request, gaussian, centroid):
    n, wave = request.int1, request.int2
    if not 1 <= n <= (20 if gaussian else 256):
        raise ValueError("ray sampling out of range")
    hx, hy = request.data[:2]
    if not np.isfinite([hx, hy]).all():
        raise ValueError("field coordinates must be finite")
    x, y, pupil_weights = _pupil(n, gaussian)
    parts = []
    for number in ([request.wave(wave)] if wave else range(1, len(request.lens.active_wavelengths)+1)):
        spectral_weight = 1. if wave else request.lens.active_wavelengths[number-1][1]
        if spectral_weight <= 0:
            continue
        s = request.system(number)
        waves = wavefront_rays(s, x, y, hx, hy, primary=not wave, experimental=True, ignore_apertures=gaussian)
        ok = np.isfinite(waves)
        if not ok.any():
            continue
        weights = pupil_weights[ok] * spectral_weight
        block = trace(s, x[ok], y[ok], hx, hy)
        directions = np.column_stack((block.l[:, -1], block.m[:, -1]))
        parts.append((waves[ok], weights, directions, np.full(ok.sum(), number)))
    if not parts:
        raise ValueError("no transmitted rays")
    values, weights, directions, numbers = map(np.concatenate, zip(*parts))
    if centroid:
        residual = centroid_residual(values, directions, weights, numbers)
    else:
        residual = values.copy()
        for number in np.unique(numbers):
            mask = numbers == number
            residual[mask] -= np.average(values[mask], weights=weights[mask])
    return np.sqrt(np.average(residual**2, weights=weights))


@register("RWCE", reconciled=True, summary="RMS wavefront to centroid, Gaussian rings; Ring, Wave, Hx, Hy")
def rwce(request):
    return rms(request, True, True)


@register("RWCH", reconciled=True, summary="RMS wavefront to chief, Gaussian rings; Ring, Wave, Hx, Hy")
def rwch(request):
    return rms(request, True, False)


@register("RWRE", summary="RMS wavefront to centroid, rectangular pupil; Samp, Wave, Hx, Hy")
def rwre(request):
    return rms(request, False, True)


@register("RWRH", reconciled=True, summary="RMS wavefront to chief, rectangular pupil; Samp, Wave, Hx, Hy")
def rwrh(request):
    return rms(request, False, False)
