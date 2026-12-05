"""偏振透过率：逐光线能流权重、各视场和波长的全瞳积分，以及 CODA。"""

import numpy as np

from ..polarization import polarization_system, polarization_trace
from ..registry import register


def ray_weights(system, px, py, hx=0., hy=0., *, catalog=None, polarization=None):
    """按光瞳输入排列的像面强度权重；被挡及追迹失败的光线贡献为零。"""
    result = polarization_trace(system, px, py, hx, hy, catalog=catalog, polarization=polarization)
    intensity = result.intensity(unpolarized=(polarization or system.lens.polarization).unpolarized)
    valid = (result.rays.error == 0) & (result.rays.vig == 0)
    return np.where(valid, intensity, 0.)


def _field(system, number):
    if number != int(number) or not 1 <= number <= len(system.lens.fields):
        raise ValueError(f"field {number} out of range")
    x, y, _ = system.lens.fields[int(number) - 1]
    sx, sy = system._field_scale()
    return x / (sx or 1.), y / (sy or 1.)


def system_transmission(lens, sampling=32, *, catalog=None, polarization=None):
    """返回 (视场, 波长) 强度透过率。sampling 为直径上的间隔数，圆边界入样，分母包含被挡光线。"""
    if not isinstance(sampling, (int, np.integer)) or not 2 <= sampling <= 2048:
        raise ValueError("sampling must be an integer in 2..2048")
    v = np.linspace(-1., 1., sampling + 1)
    block_rows = max(1, 8192 // len(v))
    result = np.empty((len(lens.fields), len(lens.active_wavelengths)))
    for w, (wave, _) in enumerate(lens.active_wavelengths):
        system = polarization_system(lens, wave)
        for f in range(len(lens.fields)):
            hx, hy = _field(system, f + 1)
            total, count = 0., 0
            for start in range(0, len(v), block_rows):
                x, y = np.meshgrid(v, v[start:start + block_rows])
                mask = x*x + y*y <= 1.
                weights = ray_weights(system, x[mask], y[mask], hx, hy, catalog=catalog, polarization=polarization)
                total += weights.sum()
                count += weights.size
            result[f, w] = total / count
    return result


@register("CODA", summary="Coating coefficients and cumulative polarized ray data by surface, wavelength, field and pupil.", reconciled=True)
def coda(request):
    wave = min(max(1, request.int2), len(request.lens.active_wavelengths))
    system = request.system(wave)
    index = request.int1 if 1 <= request.int1 <= system.items[-1].index else system.items[-1].index
    field, code, px, py = request.data[:4]
    if code != int(code) or field != int(field):
        raise ValueError("expected integer CODA data and field numbers")
    hx, hy = _field(system, min(max(1, field), len(system.lens.fields)))
    result = polarization_trace(system, px, py, hx, hy, last_surface=index)
    if result.rays.error[0] and abs(result.rays.error[0]) <= index:
        raise ValueError("polarized ray did not reach requested surface")
    return coda_value(result, index - 1, int(code))


def coda_value(result, k, code):
    """从逐面结果提取第一条光线的 CODA 数据。"""
    if code < -7:
        code = abs(code)
    if code in (0, 8):
        return result.intensity(k, unpolarized=code == 8)[0]
    c = result.coefficients[k]
    if 1 <= abs(code) <= 7:
        r, t = (c.rs, c.ts) if code < 0 else (c.rp, c.tp)
        r, t = np.ravel(r)[0], np.ravel(t)[0]
        return (abs(r)**2, abs(t)**2, 1 - abs(r)**2 - abs(t)**2, t.real, t.imag, r.real, r.imag)[abs(code) - 1]
    if code not in (101, 102, 103, 104, 105, 106, 110, 111, 112, 113, 121, 122, 123):
        return result.intensity(k)[0]
    if code >= 110:
        k = result.reporting_surface[k]
    field = result.field[0, k]
    if 101 <= code <= 106:
        value = field[(code - 101) // 2]
        return value.real if code % 2 else value.imag
    phase = np.where(np.maximum(abs(field.real), abs(field.imag)) >= 1e-8, np.angle(field), 0.)
    if code == 110:
        return (phase[0] - phase[1] + np.pi) % (2*np.pi) - np.pi
    if 111 <= code <= 113:
        return phase[code - 111]
    if (field[0] == 0. or field[1] == 0.) and np.angle(field[0]) != np.angle(field[1]):
        return (1., 0., 90. if field[0] == 0. else 0.)[code - 121]
    return result.ellipse(k)[code - 121][0]
