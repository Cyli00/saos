"""从 FFT 或 Huygens 图计算 24.1 的衍射包围、方围与两向狭缝能量操作数。"""

from functools import partial

import numpy as np
from scipy.interpolate import CubicSpline

from ..firstorder import wfno
from ..registry import register
from ..trace import trace
from . import diffraction, huygens
from .wavefront import marginal_na


def _energy_nodes(image, pitch, samples, shape, center):
    y, x = np.ogrid[:image.shape[0], :image.shape[1]]
    x, y = x - center[0], y - center[1]
    if shape == 1:
        distance = np.hypot(x, y)
    elif shape == 2:
        distance = np.broadcast_to(abs(x), image.shape)
    elif shape == 3:
        distance = np.broadcast_to(abs(y), image.shape)
    else:
        distance = np.maximum(abs(x), abs(y))
    radii = np.linspace(0., np.hypot(*image.shape)/2., samples)
    order = np.argsort(distance, axis=None)
    d = distance.ravel()[order]
    weights = image.ravel()[order]
    cumulative = np.cumsum(np.r_[0., weights])
    moment = np.cumsum(np.r_[0., weights*d])
    # 每个像元沿所选距离贡献一个像元宽的线性坡道；末节点可能只收集角点的一半。
    lo = np.searchsorted(d, radii - .5)
    hi = np.searchsorted(d, radii + .5)
    energy = cumulative[lo] + (radii + .5)*(cumulative[hi] - cumulative[lo]) - (moment[hi] - moment[lo])
    if energy[-1] > 0.:
        energy /= energy[-1]
    energy[0], energy[-1] = 0., 1.
    return radii*pitch, energy


def _interpolate_energy(radii, energy, target, inverse):
    step = radii[1]
    seed = np.interp(target, energy, radii) if inverse else None
    # DENC 的线性初猜用原始首个非零节点；正向样条把这一节点换成第二节点的四分之一。
    energy[1] = energy[2]/4.
    curve = CubicSpline(radii, energy, bc_type="natural")
    if not inverse:
        return float(np.clip(curve(min(target, radii[-1])), 0., 1.))
    lo, hi = max(0., seed-step), min(radii[-1], seed+step)
    while hi-lo > .0002:
        mid = lo + (hi-lo)/2.
        if mid == lo or mid == hi:
            break
        if curve(mid) < target:
            lo = mid
        else:
            hi = mid
    return lo + (hi-lo)/2.


def _ambiguous_fft_rim(systems, hx, hy, pupil, pitch):
    grid = np.arange(pupil) - pupil//2
    for system, _ in systems:
        rx, ry = 2*pupil*pitch*marginal_na(system, hx, hy)/system.wavelength
        if min(rx, ry) > 0. and np.any(np.isclose(np.hypot(grid/rx, grid[:, None]/ry), 1., atol=1e-12, rtol=0.)):
            return True
    return False


def _operand(request, inverse):
    field, target, shape, ref, image_sampling, delta = request.data
    if request.int1 not in range(1, 7) or field not in range(1, len(request.lens.fields)+1):
        raise ValueError("invalid diffraction energy sample size or field")
    if shape not in (1, 2, 3, 4) or ref not in range(6):
        raise ValueError("invalid diffraction energy shape or reference")
    if not np.isfinite(target) or target < 0. or (inverse and not 0. < target < 1.):
        raise ValueError("invalid diffraction energy target")
    if ref >= 3 and (image_sampling not in range(6) or not np.isfinite(delta) or delta < 0.):
        raise ValueError("invalid Huygens image sampling or spacing")
    primary = request.system()
    if primary.lens.afocal_unit or primary.has_pose:
        raise NotImplementedError("diffraction energy on afocal or posed systems is not reconciled")
    n = 16 << request.int1
    wave = request.int2
    systems = ([(request.system(wave), 1.)] if wave else
               [(request.system(i), w) for i, (_, w) in enumerate(request.lens.active_wavelengths, 1) if w > 0])
    if not systems:
        raise ValueError("no positive wavelength weights")
    sx, sy = primary._field_scale()
    fx, fy = request.lens.fields[int(field)-1][:2]
    hx, hy = fx/sx if sx else 0., fy/sy if sy else 0.
    if ref < 3:
        pitch = max(s.wavelength for s, _ in systems)*wfno(primary)/np.sqrt(n)
        try:
            image, pitch = diffraction.fft_image(systems, hx, hy, n=n, delta=pitch,
                                                  polychromatic=not wave, experimental=True)
        except diffraction.Undersampled:
            return 0.
        origin = n - 1
    else:
        pixels = 16 << int(image_sampling) if image_sampling else 2*n
        image, pitch = huygens.image(systems, hx, hy, pupil=n, pixels=pixels, delta=delta, polychromatic=not wave)
        origin = pixels//2
    total = image.sum()
    if not np.isfinite(total) or total <= 0.:
        raise ValueError("no finite positive diffraction energy")
    # 原厂边缘检查把四个角各算两次，顶点参考跳过检查。
    if ref % 3 != 2 and image[[0, -1]].sum() + image[:, [0, -1]].sum() > .01*total:
        return 0.
    if ref < 3 and _ambiguous_fft_rim(systems, hx, hy, n, pitch):
        raise NotImplementedError("FFT energy with image sampling at a pupil rim tie is not reconciled")
    if ref % 3 == 1:
        center = ((image.sum(axis=0) @ np.arange(image.shape[1]))/total,
                  (image.sum(axis=1) @ np.arange(image.shape[0]))/total)
    elif ref % 3 == 2:
        chief = trace(primary if not wave else systems[0][0], [0.], [0.], hx, hy)
        center = (origin - chief.x[0, -1]*1000/pitch, origin - chief.y[0, -1]*1000/pitch)
    else:
        center = (origin, origin)
    radii, energies = _energy_nodes(image, pitch, n, shape, center)
    return _interpolate_energy(radii, energies, target, inverse)


for _name, _inverse in (("DENC", True), ("DENF", False)):
    register(_name, summary="Diffraction energy; Samp, Wave, Field, Frac/Dist, Type, Refp, I Samp, I Delta",
             reconciled=True)(partial(_operand, inverse=_inverse))
