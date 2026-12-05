"""离轴二次曲面及 Forbes 二维自由曲面，空间与处方导数沿同一条递推传播。"""

import math

import numpy as np
from numba import njit

from . import forbes, polynomial

from .surface_layout import BASIS, COEFF, COUNT, EXTRAPOLATE, OBSCURATION, OFFSET_X, OFFSET_Y, RADIUS

OFFAXIS, QFREE = 16, 17
QFREE_INTERCEPT = -4
MAX_POWER = 20
_JIT = dict(cache=True, error_model="numpy", nogil=True)


def _cholesky():
    f, g, gamma = np.zeros((3, MAX_POWER + 1, MAX_POWER // 2 + 1))
    for m in range(1, MAX_POWER + 1):
        factor = math.comb(2 * m, m) * m / 2 ** (2 * m + 1)
        f[m, 0] = np.sqrt(m * m * factor / (2 * m - 1))
        g[m, 0] = factor / f[m, 0]
        for n in range(1, (MAX_POWER - m) // 2 + 1):
            if m == 1:
                ff = (4 * (n - 1) ** 2 * n * n + 1) / (8 * (2 * n - 1) ** 2) + (11 / 32 if n == 1 else 0)
                gg = -(2 * n * n - 1) * (n * n - 1) / (8 * (4 * n * n - 1)) - (1 / 24 if n == 1 else 0)
            else:
                if n == 1:
                    gamma[m, n] = 3 / 8 if m == 2 else (2 * m - 1) * gamma[m - 1, n] / (2 * (m - 2))
                else:
                    gamma[m, n] = n * (2 * m + 2 * n - 3) * gamma[m, n - 1] / ((m + n - 3) * (2 * n - 1))
                chi = m + n - 2
                ff = (2 * n * chi * (3 - 5 * m + 4 * n * chi) + m * m * (3 - m + 4 * n * chi)) * gamma[m, n]
                ff /= (m + 2 * n - 3) * (m + 2 * n - 2) * (m + 2 * n - 1) * (2 * n - 1)
                gg = -(2 * n * (m + n - 1) - m) * (n + 1) * (2 * m + 2 * n - 1) * gamma[m, n]
                gg /= (m + 2 * n - 2) * (m + 2 * n - 1) * (m + 2 * n) * (2 * n + 1)
            f[m, n] = np.sqrt(ff - g[m, n - 1] ** 2)
            g[m, n] = gg / f[m, n]
    return f, g


F, G = _cholesky()


def _jacobi():
    rows = np.zeros((MAX_POWER + 1, MAX_POWER // 2 + 1, 3))
    for m in range(1, MAX_POWER + 1):
        for j in range((MAX_POWER - m) // 2):
            # 24.1 的索引在 m=1 的第 5 个径向阶（其余 m 的第 3 阶）复用上一组 Jacobi 系数。
            n = j - int(j >= (4 if m == 1 else 2))
            if n == 0:
                rows[m, j] = (2, -1, 0) if m == 1 else (2 * m - 1, 2 - 2 * m, 0)
            elif m == 1 and n == 1:
                rows[m, j] = (-4 / 3, -8 / 3, -11 / 3)
            elif m == 1 and n == 2:
                rows[m, j] = (9 / 5, -24 / 5, 0)
            else:
                den = (4 * n * n - 1) * (m + n - 2) * (m + 2 * n - 3)
                a = (2 * n - 1) * (m + 2 * n - 2) * (4 * n * (m + n - 2) + (m - 3) * (2 * m - 1))
                b = -2 * (2 * n - 1) * (m + 2 * n - 3) * (m + 2 * n - 2) * (m + 2 * n - 1)
                c = n * (2 * n - 3) * (m + 2 * n - 1) * (2 * m + 2 * n - 3)
                rows[m, j] = a / den, b / den, c / den
            if m > 1 and j == 1:
                rows[m, j, 2] *= (m - 1) / (m + 1)
    return rows


ABC = _jacobi()


def _paraxial_weights():
    weights = np.zeros((MAX_POWER + 1, MAX_POWER // 2 + 1))
    for power in range(3, MAX_POWER + 1):
        highest = (power - 1) // 2
        prev2 = dprev2 = dprev = qprime = 0.0
        prev = 0.5
        for n in range(1, highest + 1):
            a, b, c = ABC[1, n - 1]
            if n >= 3:
                c = ABC[1, n - 2, 2]
            current = a * prev - c * prev2 - (0.4 if n == 3 else 0.)
            # 近轴传递从 m=1 的余弦项取径向导数：末项不计 B*P，第三项起 C 再滞后一阶。
            deriv = a * dprev - c * dprev2 + (b * prev if n < highest else 0.)
            qprime = (deriv - G[1, n - 1] * qprime) / F[1, n]
            weights[power, n] = qprime
            prev2, prev, dprev2, dprev = prev, current, dprev, deriv
    return weights


M1_PARAXIAL = _paraxial_weights()


def curvature_amplitude(params, power):
    """近轴有效二次项（mm）；包括轴对称 Qbfs 与真机近轴传递使用的 m=1 余弦分量。"""
    radial_count = max(0, (power - 2) // 2)
    coefs = np.empty(radial_count)
    amplitude = sum(params.get(13 + n, 0.) * forbes.series(coefs, 0., True, n)[0]
                    for n in range(radial_count))
    for n in range(1, (power - 1) // 2 + 1):
        amplitude += params.get(13 + radial_count + 2*n, 0.) * M1_PARAXIAL[power, n]
    return amplitude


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
    radial = max(0, (power - 4) // 2 + 1)
    coefs = row[COEFF : COEFF + radial]
    v, d, _ = forbes.series(coefs, t, True)
    env = t * (1 - t)
    m0, dm0 = env * v, (1 - 2 * t) * v + env * d
    value = gx = gy = x * 0 + y * 0 + row[COEFF - 1] * 0
    ca, cb = value + 1, value
    col = COEFF + radial
    for m in range(1, power + 1):
        nc, ns = x * ca - y * cb, y * ca + x * cb
        pp = pv = dp = dv = qv = dq = value * 0
        for n in range((power - m) // 2 + 1):
            if n == 0:
                pn, dn = t * 0 + 0.5, t * 0
            else:
                a, b, c = ABC[m, n - 1]
                pn = (a + b * t) * pv - c * pp
                dn = (a + b * t) * dv + b * pv - c * dp
                if m == 1 and n == 3:
                    pn -= 0.4
            prev = G[m, n - 1] if n else 0.0
            q = (pn - prev * qv) / F[m, n]
            q1 = (dn - prev * dq) / F[m, n]
            a, b = row[col], row[col + 1]
            harmonic = a * nc + b * ns
            value += q * harmonic
            gx += m * q * (a * ca + b * cb) + 2 * x * q1 * harmonic
            gy += m * q * (-a * cb + b * ca) + 2 * y * q1 * harmonic
            pp, pv, dp, dv, qv, dq = pv, pn, dv, dn, q, q1
            col += 2
        ca, cb = nc, ns
    return m0, dm0, value, gx, gy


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
    if 3 <= power <= 5:
        # 三至五阶的指定余弦模式给真机交点与法向增加轴对称项；SSAG、EFFL 均不含它。
        radial = 2 * row[COEFF + (2, 7, 13)[power - 3]] / F[power - 2, 1]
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
