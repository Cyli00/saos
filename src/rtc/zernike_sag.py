"""用笛卡尔角谐波和径向三项递推求 Zernike 面形，在瞳心也有解析梯度。"""

import math

import numpy as np
from numba import njit

_JIT = dict(cache=True, error_model="numpy", nogil=True)


def _fringe():
    table = []
    for n in range(11):
        for m in range(n % 2, n + 1, 2):
            for sine in range(1 + int(m > 0)):
                j = (1 + (n + m) // 2) ** 2 - 2 * m + sine
                if j <= 36:
                    table.append((j, n, m, sine))
    table.append((37, 12, 0, 0))
    return np.array(sorted(table), dtype=np.int64)[:, 1:].copy()


def _standard():
    rows = []
    for n in range(21):
        base = n * (n + 1) // 2
        for i in range(n + 1):
            m = 2 * ((i + 1) // 2) if n % 2 == 0 else 1 + 2 * (i // 2)
            rows.append((n, m, (base + i + 1) % 2 if m else 0))
    return np.array(rows, dtype=np.int64)


STANDARD, FRINGE = _standard(), _fringe()


@njit(**_JIT)
def _radial(k, m, t):
    p, d, dd = 1.0, 0.0, 0.0
    prev = dp = ddp = 0.0
    for j in range(1, k + 1):
        if j == 1:
            a, da, b = (m + 2) * t - m - 1, m + 2, 0.0
        else:
            s = 2 * j + m
            den = 2 * j * (j + m) * (s - 2)
            factor = (s - 1) * s * (s - 2) / den
            a, da = factor * (2 * t - 1) - (s - 1) * m * m / den, 2 * factor
            b = -2 * (j - 1) * (j + m - 1) * s / den
        new = a * p + b * prev, a * d + da * p + b * dp, a * dd + 2 * da * d + b * ddp
        prev, dp, ddp = p, d, dd
        p, d, dd = new
    return p, d, dd


def annular_recurrence(epsilon):
    """在环带上对 t^m 权重正交化；Gauss 求积精确覆盖 80 项所需的最高多项式次数。"""
    nodes, weights = np.polynomial.legendre.leggauss(24)
    t = (1 + nodes) * (1 - epsilon**2) / 2 + epsilon**2
    table = np.zeros((13, 7, 3))
    for m in range(13):
        w = weights * t**m / (2 if m == 0 else 4)
        current = np.full_like(t, 1 / np.sqrt(w.sum()))
        previous = np.zeros_like(t)
        norm = 0.0
        for j in range(7):
            center = np.sum(w * t * current * current)
            following = (t - center) * current - norm * previous
            next_norm = np.sqrt(np.sum(w * following * following))
            table[m, j] = center, next_norm, 1 / np.sqrt(w.sum())
            previous, current, norm = current, following / next_norm, next_norm
    return table.ravel()


@njit(**_JIT)
def _annular(k, m, t, table):
    start = m * 21
    p, d, dd = table[start + 2], 0.0, 0.0
    prev = dp = ddp = norm = 0.0
    for j in range(k):
        a, b = table[start + 3 * j], table[start + 3 * j + 1]
        new = ((t - a) * p - norm * prev) / b, ((t - a) * d + p - norm * dp) / b, ((t - a) * dd + 2 * d - norm * ddp) / b
        prev, dp, ddp, norm = p, d, dd, b
        p, d, dd = new
    return p, d, dd


@njit(**_JIT)
def _terms(coefs, x, y, radius, fringe, annular, term):
    u, v = x / radius, y / radius
    t = u * u + v * v
    f = dx = dy = dxx = dxy = dyy = 0.0
    w = complex(u, v)
    orders = FRINGE if fringe else STANDARD
    for i in range(len(coefs)) if term < 0 else range(term, term + 1):
        c = coefs[i] if term < 0 else 1.0
        if c == 0.0:
            continue
        n, m, sine = orders[i]
        k = (n - m) // 2
        if len(annular):
            p, d, dd = _annular(k, m, t, annular)
        else:
            p, d, dd = _radial(k, m, t)
            if not fringe:
                c *= math.sqrt((2 if m else 1) * (n + 1))
        a = w**m if m else 1.0 + 0j
        b = m * w ** (m - 1) if m else 0j
        h = m * (m - 1) * w ** (m - 2) if m > 1 else 0j
        if sine:
            a, b, h = -1j * a, -1j * b, -1j * h
        ax, ay = b.real, -b.imag
        f += c * p * a.real
        dx += c * (p * ax + 2 * u * d * a.real)
        dy += c * (p * ay + 2 * v * d * a.real)
        dxx += c * (p * h.real + 4 * u * d * ax + (2 * d + 4 * u * u * dd) * a.real)
        dxy += c * (-p * h.imag + 2 * d * (v * ax + u * ay) + 4 * u * v * dd * a.real)
        dyy += c * (-p * h.real + 4 * v * d * ay + (2 * d + 4 * v * v * dd) * a.real)
    inv = 1 / radius
    return f, dx * inv, dy * inv, dxx * inv * inv, dxy * inv * inv, dyy * inv * inv


@njit(**_JIT)
def evaluate(coefs, x, y, radius, fringe, extrapolate, epsilon, annular, term):
    t = (x / radius) ** 2 + (y / radius) ** 2
    if (not extrapolate and t > 1.0) or t < epsilon * epsilon:
        return 0.0, 0.0, 0.0, 0.0, 0.0, 0.0
    result = _terms(coefs, x, y, radius, fringe, annular, term)
    if len(annular) == 0:
        return result
    h = 1e-4 * radius
    xp = _terms(coefs, x + h, y, radius, fringe, annular, term)
    xm = _terms(coefs, x - h, y, radius, fringe, annular, term)
    yp = _terms(coefs, x, y + h, radius, fringe, annular, term)
    ym = _terms(coefs, x, y - h, radius, fringe, annular, term)
    scale = 0.5 / h
    return (result[0], (xp[0] - xm[0]) * scale, (yp[0] - ym[0]) * scale, (xp[1] - xm[1]) * scale, (xp[2] - xm[2]) * scale, (yp[2] - ym[2]) * scale)
