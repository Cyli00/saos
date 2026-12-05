"""FFT 像面强度和复 OTF，光瞳间距由方向孔径、波长及像元间距决定。"""

from __future__ import annotations

import numpy as np
from scipy.interpolate import CubicSpline

from ..psf import _check_opd
from ..trace import trace
from .wavefront import marginal_na, wavefront_rays


class Undersampled(ValueError):
    """光瞳采样不足以区分完整的相位周期。"""


def pupil_amplitude(system, x, y):
    """归一化入瞳坐标处的场振幅。GFAC 依次给出切趾因子和切趾类型，强度权重为振幅平方。"""
    fields = system.lens.raw.get("GFAC", "GFAC 0 0").split()
    factor, kind = float(fields[1]), int(fields[2])
    radius2 = x*x + y*y
    if kind == 0:
        return np.ones_like(radius2)
    if kind == 1 and np.isfinite(factor):
        return np.exp(-factor*radius2)
    if kind == 2 and system.lens.aperture_type != "OBNA":
        if not system.finite_object:
            return np.ones_like(radius2)
        distance = system.object_thickness + system.entrance_pupil()[0]
        return (1 + (system.pupil_radius()/distance)**2 * radius2)**(-.75)
    raise NotImplementedError("unsupported pupil apodization")


def _pupil(system, hx, hy, n, radii, primary, aberrated, experimental, check_sampling=False):
    axis = np.arange(n) - n//2
    x, y = np.meshgrid(axis/radii[0], axis/radii[1])
    disk = np.hypot(x, y) <= 1 + 8*np.finfo(float).eps
    phase = np.full(x.shape, np.nan)
    phase[disk] = wavefront_rays(system, x[disk], y[disk], hx, hy, primary=primary, experimental=experimental)
    valid = np.isfinite(phase)
    if valid.sum() < 4:
        raise ValueError("fewer than four transmitted pupil samples")
    if check_sampling:
        for axis_number in (0, 1):
            if np.any(np.abs(np.diff(phase, axis=axis_number)) >= 1.):
                raise Undersampled("pupil phase changes by a full wave between adjacent rays")
    amplitude = np.where(valid, pupil_amplitude(system, x, y), np.nan)
    yy, xx = np.ogrid[1:n-1, 1:n-1]
    checker = (xx+yy) % 2 == 0
    # 实、虚振幅的逆变换显示交错格点取四邻点均值，中心相位单独实追，中心振幅仍取均值。
    for values in (amplitude, phase):
        mean = (values[:-2, 1:-1] + values[2:, 1:-1] + values[1:-1, :-2] + values[1:-1, 2:]) / 4
        use = checker & np.isfinite(mean) & valid[1:-1, 1:-1]
        if values is phase:
            use[n//2-1, n//2-1] = False
        values[1:-1, 1:-1][use] = mean[use]
    if not aberrated:
        phase[valid] = 0.
    pupil = np.zeros(x.shape, dtype=complex)
    pupil[valid] = amplitude[valid]*np.exp(2j*np.pi*phase[valid])
    return pupil


def fft_image(systems, hx=0., hy=0., *, n=64, delta=0., output=None, normalize=False, kind="Linear",
              polychromatic=False, experimental=False):
    """FFT PSF。delta 为 µm，零取自动采样，负数用全光瞳。返回强度或复振幅分量与像元间距。"""
    systems = [(s, w) for s, w in systems if w > 0]
    if not systems or not np.isfinite(delta):
        raise ValueError("positive wavelength weights and a finite image delta are required")
    if n < 8 or n > 1024 or n % 2:
        raise ValueError("FFT pupil sampling requires an even size between 8 and 1024")
    m = 2*n
    if output is None:
        output = m
    if output < 2 or output > m or output % 2:
        raise ValueError("FFT image size must be even and at most twice the pupil sampling")
    if kind not in ("Linear", "Real", "Imaginary"):
        raise NotImplementedError(f"unsupported FFT PSF type {kind}")
    for system, _ in systems:
        _check_opd(system, experimental)
    ref = systems[0][0].primary_system() if polychromatic else systems[0][0]
    if polychromatic and kind != "Linear":
        systems, polychromatic = [(ref, 1.)], False
    if ref.has_pose and polychromatic and len(systems) > 1:
        raise NotImplementedError("polychromatic FFT PSF pupil sampling is not reconciled for tilted or decentred systems")
    na = marginal_na(ref, hx, hy)
    if min(na) <= 0:
        raise ValueError("degenerate exit pupil")
    shortest = min(s.wavelength for s, _ in systems)
    full = n//2 - 1
    radius = full/np.sqrt(n/32) if delta == 0 else full if delta < 0 else m*delta*max(na)/shortest
    if radius > full*(1+1e-12) or radius <= 1:
        raise Undersampled("image delta overfills or undersamples the pupil")
    pitch = shortest * radius / (m * max(na))
    total, weight_sum = np.zeros((output, output)), 0.
    index = (np.arange(output) - (output//2-1)) % m
    for system, weight in systems:
        radii = radius * (shortest/system.wavelength) * (na/max(na))
        pupil = _pupil(system, hx, hy, n, radii, polychromatic, True, experimental, check_sampling=True)
        count = np.abs(pupil).sum()
        field = np.fft.ifft2(np.fft.ifftshift(np.pad(pupil, n//2))) * (m*m/count)
        field = field[np.ix_(index, index)]
        if kind == "Linear":
            value = abs(field)**2
        else:
            value = field.real if kind == "Real" else field.imag
        relative = weight/system.wavelength**2
        total += relative * value
        weight_sum += relative
    result = total/weight_sum
    if normalize and kind == "Linear" and result.max() > 0:
        result /= result.max()
    return result, pitch


def otf_axes(system, hx, hy, n, aberrated, *, primary=False, check_sampling=False):
    """每个像面轴的复 OTF 与频率间距（cycles/mm）。"""
    if not 8 <= n <= 1024 or n % 2:
        raise ValueError("FFT pupil sampling requires an even size between 8 and 1024")
    pupil = _pupil(system, hx, hy, n, (n//2-1, n//2-1), primary, aberrated, True, check_sampling)
    spectrum = np.fft.fft2(pupil, s=(2*n, 2*n), axes=(0, 1))
    auto = np.fft.ifft2(np.abs(spectrum)**2) / np.sum(np.abs(pupil)**2)
    chief = trace(system, [0.], [0.], hx, hy)
    cosines = np.array([chief.l[0, -1], chief.m[0, -1]])
    cutoff = 2*marginal_na(system, hx, hy)*(abs(chief.n[0, -1]) / np.hypot(cosines, chief.n[0, -1]))/(.001*system.wavelength)
    return ((auto[0, :n], cutoff[0]/(n-1)), (auto[:n, 0], cutoff[1]/(n-1)))


def interpolate(values, step, frequencies):
    """在频率覆盖范围内三次样条插值，截止频率以外返回零。"""
    spline = CubicSpline(step*np.arange(len(values)), values, bc_type="natural", extrapolate=False)
    return np.nan_to_num(spline(frequencies))


def _display_curve(x, y, frequencies):
    # 24.1 的 300 点显示样条右端满足 L² S″(L) = 3(L S′(L) − S(L))，末端测得的三次段直接给出此关系。
    length = x[-1]
    natural = CubicSpline(x, y, bc_type="natural")
    response = CubicSpline(x, np.zeros_like(y), bc_type=((2, 0.), (2, 1.)))
    curvature = 3*(length*natural(length, 1)-y[-1]) / (length**2 - 3*length*response(length, 1))
    return natural(frequencies) + curvature*response(frequencies)


def mtf(systems, hx, hy, frequencies, n, aberrated, *, kind="Modulation", display_top=None, polychromatic=None, check_sampling=False):
    """多波长先按谱权重叠加复 OTF，再取调制、实部、虚部或相位。display_top 指定分析的中间显示网格。"""
    systems = [(s, w) for s, w in systems if w > 0]
    if not systems:
        raise ValueError("no wavelengths with positive weight")
    primary = len(systems) > 1 if polychromatic is None else polychromatic
    parts = [(otf_axes(s, hx, hy, n, aberrated, primary=primary, check_sampling=check_sampling), w) for s, w in systems]
    cutoff = max(step*(n-1) for axes, _ in parts for _, step in axes)
    freq = np.linspace(0., cutoff, 41) if frequencies is None else np.atleast_1d(np.asarray(frequencies, float))
    if np.any(~np.isfinite(freq)) or np.any(freq < 0):
        raise ValueError("frequencies must be finite and nonnegative")
    nodes = np.linspace(0., display_top, n) if display_top is not None else freq
    result = {"frequency": freq, "cutoff": cutoff}
    for dim, label in enumerate(("sagittal", "tangential")):
        value = sum(weight * interpolate(*axes[dim], nodes) for axes, weight in parts) / sum(w for _, w in parts)
        if kind == "Modulation":
            curve = abs(value)
        elif kind == "SquareWave" and display_top is not None:
            modulation = abs(value)
            curve = np.ones_like(modulation)
            for index in range(1, n):
                harmonics = np.arange(1, (n-1)//index+1, 2)
                alternating = np.ones(len(harmonics))
                alternating[1::2] = -1.
                curve[index] = (4/np.pi)*np.sum(alternating * modulation[index*harmonics] / harmonics)
        elif kind == "Real":
            curve = value.real
        elif kind == "Imaginary":
            curve = value.imag
        elif kind == "Phase" and display_top is None:
            curve = np.degrees(np.angle(value))
        else:
            raise NotImplementedError(f"unsupported FFT MTF type {kind}")
        if display_top is not None:
            curve = _display_curve(nodes, curve, freq)
        result[label] = np.clip(curve, 0., 1.) if kind in ("Modulation", "SquareWave") else curve
    return result


def _operand(request, direction):
    sampling, wave = request.int1, request.int2
    field, frequency, grid, data = request.data[:4]
    if sampling not in range(1, 7) or field not in range(1, len(request.lens.fields)+1):
        raise ValueError("invalid FFT operand sample size or field number")
    if not np.isfinite(frequency) or frequency < 0 or grid not in (0., 1.) or data not in (0., 1., 2., 3.):
        raise ValueError("invalid FFT operand frequency, grid or data type")
    if not grid:
        raise NotImplementedError("the sparse MTF operand integration is not reconciled")
    if direction in ("N", "X") and data:
        raise ValueError("minimum and maximum MTF support modulation only")
    wavelengths = ([(request.system(wave), 1.)] if wave else
                   [(request.system(i), w) for i, (_, w) in enumerate(request.lens.active_wavelengths, 1) if w > 0])
    fx, fy = request.lens.fields[int(field)-1][:2]
    sx, sy = request.system()._field_scale()
    try:
        result = mtf(wavelengths, fx/sx if sx else 0., fy/sy if sy else 0., [frequency], 16 << sampling, True,
                     kind=("Modulation", "Real", "Imaginary", "Phase")[int(data)], polychromatic=wave == 0, check_sampling=True)
    except Undersampled as exc:
        raise NotImplementedError("automatic resampling of the MTF operand is not reconciled") from exc
    t, s = result["tangential"][0], result["sagittal"][0]
    return {"T": t, "S": s, "A": (t+s)/2, "N": min(t, s), "X": max(t, s)}[direction]


def _register_mtf():
    from functools import partial

    from ..registry import register

    for suffix in ("T", "S", "A", "N", "X"):
        register("MTF"+suffix, summary="FFT MTF; Samp, Wave, Field, Freq, Grid, Data Type")(partial(_operand, direction=suffix))


_register_mtf()


def _overlap_integral(system, hx, hy, dim, half_shift, nodes, weights, primary, aberrated):
    span = 1.-half_shift
    along = np.r_[-(nodes+1), nodes+1]*span/2
    height = np.sqrt(np.maximum(0., 1.-(abs(along)+half_shift)**2))
    across = height[:, None]*nodes
    weight = np.tile(weights, 2)[:, None]*height[:, None]*weights*span/2

    def pupil(shift):
        u, v = np.broadcast_arrays(along[:, None]+shift, across)
        x, y = (v, u) if dim else (u, v)
        waves = wavefront_rays(system, x, y, hx, hy, primary=primary, experimental=True)
        amplitude = pupil_amplitude(system, x, y)
        return np.where(np.isfinite(waves), amplitude*np.exp(2j*np.pi*waves) if aberrated else amplitude, 0.)

    if half_shift == 0.:
        return np.sum(weight*abs(pupil(0.))**2)
    return np.sum(weight*pupil(half_shift)*np.conj(pupil(-half_shift)))


def autocorrelation(systems, hx, hy, frequencies, n=64, aberrated=True):
    """在指定频率直接积分平移后两个光瞳的交集，频率无插值；n 为交集两侧各自的高斯积分阶数。"""
    from scipy.special import roots_legendre

    if not isinstance(n, int) or not 4 <= n <= 256:
        raise ValueError("pupil quadrature order must be from 4 to 256")
    systems = [(s, w) for s, w in systems if w > 0]
    freq = np.atleast_1d(np.asarray(frequencies, dtype=float))
    if not systems or freq.ndim != 1 or not np.isfinite(freq).all() or (freq < 0).any():
        raise ValueError("positive spectral weights and finite nonnegative frequencies are required")
    nodes, weights = roots_legendre(n)
    curves = np.zeros((2, len(freq)), dtype=complex)
    cutoff = 0.
    for system, wt in systems:
        chief = trace(system, [0.], [0.], hx, hy)
        axis_cosines = np.array([chief.l[0, -1], chief.m[0, -1]])
        axis_cutoff = 2*marginal_na(system, hx, hy)*abs(chief.n[0, -1])/np.hypot(axis_cosines, chief.n[0, -1])/(.001*system.wavelength)
        cutoff = max(cutoff, *axis_cutoff)
        for dim in (0, 1):
            power = _overlap_integral(system, hx, hy, dim, 0., nodes, weights, len(systems)>1, aberrated)
            if power <= 0:
                raise ValueError("empty pupil in autocorrelation integral")
            for j, f in enumerate(freq):
                if f == 0:
                    curves[dim, j] += wt
                elif f < axis_cutoff[dim]:
                    overlap = _overlap_integral(system, hx, hy, dim, f/axis_cutoff[dim], nodes, weights, len(systems)>1, aberrated)
                    curves[dim, j] += wt*overlap/power
    curves = abs(curves)/sum(w for _, w in systems)
    return {"frequency": freq, "cutoff": cutoff, "sagittal": curves[0], "tangential": curves[1]}
