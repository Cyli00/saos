"""离轴二次曲面及 Forbes 二维自由曲面，空间与处方导数沿同一条递推传播。"""

import math

import numpy as np
from numba import njit

from . import polynomial

from .surface_layout import BASIS, COEFF, COUNT, EXTRAPOLATE, OBSCURATION, OFFSET_X, OFFSET_Y, RADIUS

OFFAXIS, QFREE = 16, 17
QFREE_INTERCEPT = -4
MAX_POWER = 20
_JIT = dict(cache=True, error_model="numpy", nogil=True)


Q0 = (0.0, 1.0, math.sqrt(1 / 2), math.sqrt(8 / 27), math.sqrt(1 / 5))
INVERSE_F1 = (0.0, math.sqrt(32 / 7), math.sqrt(32 / 19))


@njit(**_JIT)
def _off_axis(row, x, y):
    c, k, offset = row[OFFSET_X], row[OFFSET_Y], row[EXTRAPOLATE]
    radius = row[RADIUS]
    h = np.sqrt(1 - k * (c * offset) ** 2)
    sn = c * offset / h
    cs = np.sqrt(1 - sn * sn)
    a = c * (1 + k * cs * cs)
    b = h - c * k * sn * cs * y
    d = c * (x * x + (1 + k * sn * sn) * y * y)
    root = np.sqrt(b * b - a * d)
    z = d / (b + root)
    zx = c * x / root
    zy = c * ((1 + k * sn * sn) * y + k * sn * cs * z) / root
    dz, dx, dy = polynomial.xy(row[COEFF:], x, y, radius)
    return z + dz, zx + dx, zy + dy


@njit(**_JIT)
def _harmonics(row, power, x, y, t):
    radial = row[COEFF] if power == 4 else 0.0
    m0, dm0 = radial * t * (1 - t), radial * (1 - 2 * t)
    other = dx = dy = 0.0 * x + 0.0 * y + 0.0 * row[COUNT]
    ca, cb = other + 1, other
    col = COEFF + int(power == 4)
    for m in range(1, power + 1):
        nc, ns = x * ca - y * cb, y * ca + x * cb
        for n in range((power - m) // 2 + 1):
            q, dq = Q0[m], 0.0
            if n == 1:
                q = ((1 - t) * 0.5 if m == 1 else 1.125 - t) * INVERSE_F1[m]
                dq = (-0.5 if m == 1 else -1.0) * INVERSE_F1[m]
            a, b = row[col], row[col + 1]
            harmonic = a * nc + b * ns
            other += q * harmonic
            dx += m * q * (a * ca + b * cb) + 2 * x * dq * harmonic
            dy += m * q * (-a * cb + b * ca) + 2 * y * dq * harmonic
            col += 2
        ca, cb = nc, ns
    return m0, dm0, other, dx, dy


@njit(**_JIT)
def _q_free(row, x, y, normal):
    c, k = row[OFFSET_X], row[OFFSET_Y]
    x, y = x - row[EXTRAPOLATE], y - row[OBSCURATION]
    radius = row[RADIUS]
    r2 = x * x + y * y
    a, b = k * c * c, (1 + k) * c * c
    root = np.sqrt(1 - b * r2)
    projection = np.sqrt(1 - a * r2) / root
    u, v = x / radius, y / radius
    t = u * u + v * v
    power = int(row[COUNT].real)
    m0, d0, other, du, dv = _harmonics(row, power, u, v, t)
    sag = c * r2 / (1 + root) + projection * (m0 + other)
    # OpticStudio 24.1 的法向只对旋转对称项求投影因子的导数，在偏心基底的顶点取轴向法线。
    if power in (3, 4):
        # 三、四阶的指定余弦模式给真机交点与法向增加轴对称项；SSAG、EFFL 均不含它。
        radial = 2 * INVERSE_F1[power - 2] * row[COEFF + (2 if power == 3 else 7)]
        m0 += radial * t * (1 - t)
        d0 += radial * (1 - 2 * t)
        if not normal:
            sag += projection * radial * t * (1 - t)
    proj_der = projection * (b / (1 - b * r2) - a / (1 - a * r2)) * (m0 if normal else m0 + other)
    slope = c / root + proj_der + 2 * projection * d0 / (radius * radius)
    if normal and r2.real == 0:
        return sag, sag * 0, sag * 0
    return sag, x * slope + projection * du / radius, y * slope + projection * dv / radius


@njit(**_JIT)
def gradient(row, x, y):
    if row[BASIS].real == OFFAXIS:
        return _off_axis(row, x, y)
    return _q_free(row, x, y, row[BASIS].real != QFREE_INTERCEPT)


@njit(**_JIT)
def normal_cross(row, x, y):
    return gradient(row, x, y + 1e-24j)[1].imag * 1e24


@njit(**_JIT)
def evaluate(row, x, y):
    f, dx, dy = gradient(row, x, y)
    _, ax, ay = gradient(row, x + 1e-24j, y)
    _, _, by = gradient(row, x, y + 1e-24j)
    return f, dx, dy, ax.imag * 1e24, ay.imag * 1e24, by.imag * 1e24


@njit(**_JIT)
def derivative(row, col, x, y):
    values = row.astype("complex128")
    values[col] += 1e-24j
    f, dx, dy = gradient(values, x, y)
    return f.imag * 1e24, dx.imag * 1e24, dy.imag * 1e24
