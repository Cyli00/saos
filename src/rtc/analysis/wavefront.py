"""像面波前，以主波长出瞳轴向位置构造各分析要求的参考球。"""

from __future__ import annotations

import numpy as np
from scipy.linalg import lstsq

from ..psf import opd_from_trace
from ..trace import trace


def wavefront_rays(system, x, y, hx=0.0, hy=0.0, *, primary=False, experimental=False, ignore_apertures=False):
    """返回归一化光瞳上的 OPD（波），丢失的光线为 NaN。primary 选择球心和主光线方向。"""
    ref_system = system.primary_system() if primary else system
    chief = trace(ref_system, [0.0], [0.0], hx, hy)
    if chief.error[0]:
        raise ValueError("主光线被挡或无法到达像面")
    center = np.array([chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]])
    axial = system.primary_system().exit_pupil()[0]
    cosine = ref_system.items[-1].sign * chief.n[0, -1]
    if not np.isfinite(axial) or cosine == 0 or axial == 0:
        raise NotImplementedError("a finite nonzero exit-pupil distance is required")
    radius = axial / cosine
    reference = center, abs(radius), np.sign(radius)
    x, y = np.broadcast_arrays(np.asarray(x, dtype=float), np.asarray(y, dtype=float))
    normal = ref_system.items[-1].sign * np.array([chief.l[0, -1], chief.m[0, -1], chief.n[0, -1]]) if system.lens.afocal_unit else None
    output = np.empty(x.size)
    for start in range(0, x.size, 8192):
        section = slice(start, start + 8192)
        block = trace(system, np.r_[0.0, x.flat[section]], np.r_[0.0, y.flat[section]], hx, hy)
        if ignore_apertures:
            block.vig.fill(0)
        opd, _ = opd_from_trace(system, block, hx=hx, hy=hy, reference=reference, experimental=experimental, obscured_reference=True, plane_normal=normal)
        output[section] = opd[1:] / (system.wavelength * 1e-3)
    return output.reshape(x.shape)


def marginal_na(system, hx, hy):
    """沿光瞳 X/Y 轴取正负边缘方向与主光线夹角的正弦均值，乘像方折射率。"""
    block = trace(system, [0., 1., -1., 0., 0.], [0., 0., 0., 1., -1.], hx, hy)
    if block.error.any():
        raise NotImplementedError("cannot determine image sampling with a lost marginal ray")
    directions = np.column_stack((block.l[:, -1], block.m[:, -1], block.n[:, -1]))
    apertures = np.linalg.norm(np.cross(directions[1:], directions[0]), axis=1)
    return abs(system.n_before(len(system.items) - 1)) * apertures.reshape(2, 2).mean(axis=1)


def samples(system, hx, hy, size, *, primary=False, subaperture=(0., 0., 1.), exit_shape=False, vertex=False, experimental=False):
    """方格光瞳波前，中心在 size/2，正边缘在最后一点；返回 X、Y 和波前，光瞳外为 NaN。"""
    if size not in (32, 64, 128, 256, 512, 1024, 2048):
        raise ValueError("sampling must be a power of two from 32 through 2048")
    axis = (np.arange(size) - size // 2) / (size // 2 - 1)
    x, y = np.meshgrid(axis, axis)
    sx, sy, sr = subaperture
    if not np.isfinite([sx, sy, sr]).all() or sr <= 0:
        raise ValueError("subaperture requires finite coordinates and positive radius")
    if exit_shape:
        na = marginal_na(system, hx, hy)
        if min(na) <= 0:
            raise ValueError("degenerate exit pupil")
        x, y = x * (max(na) / na[0]), y * (max(na) / na[1])
    disk = np.hypot(x, y) <= 1
    waves = np.full(x.shape, np.nan)
    waves[disk] = wavefront_rays(system, sx + sr * x[disk], sy + sr * y[disk], hx, hy,
                                 primary=primary, experimental=experimental)
    if vertex:
        chief = trace(system, [0.], [0.], hx, hy)
        ref = system.primary_system()
        z, mag = ref.exit_pupil()
        scale = ref.stop_pupil_radius() * abs(mag) / (z * system.wavelength * 1e-3)
        waves += scale * (chief.x[0, -1] * x + chief.y[0, -1] * y)
    return x, y, waves


def untilted(x, y, waves, *, keep_piston=False):
    """去掉采样光瞳上最小二乘拟合的平移和倾斜。"""
    plane = np.column_stack((np.ones(x.size), x, y))
    fit, _, rank, _ = lstsq(plane, waves, lapack_driver="gelsy")
    if rank < 3:
        raise ValueError("fewer than three independent pupil samples")
    if keep_piston:
        fit[0] = 0.
    return waves - plane @ fit


def centroid_residual(waves, directions, weights, wavelength, *, mirrored=False):
    """各波长去各自的平移，同视场共用像方方向余弦的倾斜。输入 waves 的单位是各自的波。"""
    residual = np.array(waves, dtype=float, copy=True)
    weights = np.array(weights, dtype=float, copy=True)
    for number in np.unique(wavelength):
        sel = wavelength == number
        if not np.any(weights[sel]):
            if np.any(weights):
                residual[sel] -= np.mean(residual[sel])
                continue
            weights[:] = 1.
        residual[sel] -= np.average(residual[sel], weights=weights[sel])
    axes = directions[:, 1:] if mirrored else directions
    axes = axes - np.average(axes, axis=0, weights=weights)
    scale = np.sqrt(weights)
    tilt = lstsq(axes * scale[:, None], residual * scale, lapack_driver="gelsy")[0]
    return residual - axes @ tilt
