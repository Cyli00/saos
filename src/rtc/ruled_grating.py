"""曲面光栅的基底、沟槽计数与切向频率。距离用毫米，间距用微米，沟槽数以波计。"""

import numpy as np
from numba import njit

from . import grating, implicit, zoned
from .surface_layout import BASIS, COEFF, OFFSET_X, OFFSET_Y

RADIAL, TOROIDAL = 18, 19
_JIT = dict(cache=True, nogil=True, error_model="numpy")


@njit(**_JIT)
def sag(row, x, y):
    if row[BASIS].real <= zoned.BINARY3:
        return zoned.sag(row, x, y)
    params = row[COEFF:]
    if row[BASIS].real >= grating.ELLIPTICAL1:
        return grating.sag(int(row[BASIS].real), x, y, params)
    c, k = row[OFFSET_X], row[OFFSET_Y]
    if row[BASIS].real == TOROIDAL:
        return implicit.torus(x, y, np.array((c, k, params[0])))
    t = x * x + y * y
    root = np.sqrt(1 - (1 + k) * c * c * t)
    z = c * t / (1 + root)
    value = slope = t * 0 + c * 0.0
    for i in range(7, -1, -1):
        slope = slope * t + value + params[i]
        value = (value + params[i]) * t
    slope = c / root + 2 * slope
    return z + value, x * slope, y * slope


@njit(**_JIT)
def _frequency(terms, u):
    low = 0
    for i in range(2, len(terms), 2):
        if terms[i] != 0:
            low = -i // 2
    if u.real == 0 and low:
        return u * 0
    value = u * 0 + terms[0] * 0
    for degree in range(len(terms) // 2, low - 1, -1):
        slot = -2 * degree if degree <= 0 else 2 * degree - 1
        value = value * u + (terms[slot] if slot < len(terms) else 0.0)
    if value == 0.0:
        return value
    return 1000 * u ** (-low) / value


@njit(**_JIT)
def phase(row, x, y):
    if row[BASIS].real <= zoned.BINARY3:
        return zoned.phase(row, x, y, True)
    params = row[COEFF:]
    if row[BASIS].real >= grating.ELLIPTICAL1:
        return grating.phase(int(row[BASIS].real), x, y, params)
    if row[BASIS].real == TOROIDAL:
        freq = 1000 * params[1]
        return y * freq, x * 0.0, freq
    r2 = x * x + y * y
    if not len(params[14:]) or r2.real == 0:
        zero = x * 0 + y * 0 + params[0] * 0
        return zero, zero, zero
    r = np.sqrt(r2)
    u = r / params[13]
    terms = params[14:]
    freq = _frequency(terms, u)
    # 24.1 的沟槽计数在等距半径点按 Boole 权重累计，方向使用交点的瞬时线密度。
    total = (
        (7 * _frequency(terms, u * 0) + 32 * _frequency(terms, u * 0.25) + 12 * _frequency(terms, u * 0.5) + 32 * _frequency(terms, u * 0.75) + 7 * freq)
        * r
        / 90.0
    )
    if params[8].real != 0:
        _, zx, zy = sag(row, x, y)
        freq *= np.sqrt(1 + zx * zx + zy * zy)
    return total, x / r * freq, y / r * freq


@njit(**_JIT)
def evaluated(row, x, y, diffraction):
    if diffraction:
        f, dx, dy = phase(row, x, y)
        _, ax, ay = phase(row, x + 1e-24j, y)
        _, _, by = phase(row, x, y + 1e-24j)
    else:
        f, dx, dy = sag(row, x, y)
        _, ax, ay = sag(row, x + 1e-24j, y)
        _, _, by = sag(row, x, y + 1e-24j)
    return f, dx, dy, ax.imag * 1e24, ay.imag * 1e24, by.imag * 1e24


@njit(**_JIT)
def derivative(row, col, x, y, diffraction):
    values = row.astype("complex128")
    values[col] += 1e-24j
    if diffraction:
        f, dx, dy = phase(values, x, y)
    else:
        f, dx, dy = sag(values, x, y)
    return f.imag * 1e24, dx.imag * 1e24, dy.imag * 1e24
