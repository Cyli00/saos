"""Forbes 旋转对称基底的三项递推；随递推传播对归一化半径平方的一、二阶导。"""

import math

import numpy as np
from numba import njit

MAX_TERMS = 100
_JIT = dict(cache=True, error_model="numpy", nogil=True)


def _recurrence():
    f, g, h = np.zeros((3, MAX_TERMS))
    f[0], g[0] = 2.0, -0.5
    for n in range(1, MAX_TERMS):
        f[n] = math.sqrt(n * (n + 1) + 3 - g[n - 1] ** 2 - (h[n - 2] ** 2 if n >= 2 else 0))
        h[n - 1] = -n * (n + 1) / (2 * f[n - 1])
        g[n] = -(1 + g[n - 1] * h[n - 1]) / f[n]
    return f, g, h


F, G, H = _recurrence()


@njit(**_JIT)
def _next(a, da, b, p, q):
    return (a * p[0] + b * q[0], a * p[1] + da * p[0] + b * q[1], a * p[2] + 2 * da * p[1] + b * q[2])


@njit(**_JIT)
def series(coefs, t, bfs, term=-1):
    zero = (0.0, 0.0, 0.0)
    p0 = p1 = q0 = q1 = zero
    v = d = dd = 0.0
    for n in range(len(coefs) if term < 0 else term + 1):
        if bfs:
            if n == 0:
                p = (2.0, 0.0, 0.0)
            elif n == 1:
                p = (6.0 - 8.0 * t, -8.0, 0.0)
            else:
                p = _next(2.0 - 4.0 * t, -4.0, -1.0, p1, p0)
            g = G[n - 1] if n else 0.0
            h = H[n - 2] if n >= 2 else 0.0
            q = ((p[0] - g * q1[0] - h * q0[0]) / F[n], (p[1] - g * q1[1] - h * q0[1]) / F[n], (p[2] - g * q1[2] - h * q0[2]) / F[n])
            p0, p1 = p1, p
        elif n == 0:
            q = (1.0, 0.0, 0.0)
        elif n == 1:
            q = (6.0 * t - 5.0, 6.0, 0.0)
        else:
            den = 2.0 * n * (n + 4) * (2 * n + 2)
            a = (2 * n + 3) * (2 * n + 4) * (2 * n + 2) / den
            b = -2.0 * (n - 1) * (n + 3) * (2 * n + 4) / den
            q = _next(a * (2 * t - 1) - 16 * (2 * n + 3) / den, 2 * a, b, q1, q0)
        q0, q1 = q1, q
        c = coefs[n] if term < 0 else int(n == term)
        v, d, dd = v + c * q[0], d + c * q[1], dd + c * q[2]
    return v, d, dd


@njit(**_JIT)
def departure(coefs, bfs, term, x, y, radius, curvature, conic):
    r2 = x * x + y * y
    inv = 1.0 / (radius * radius)
    t = r2 * inv
    v, d, dd = series(coefs, t, bfs, term)
    if bfs:
        env, de, dde = t * (1 - t), 1 - 2 * t, -2.0
    else:
        env, de, dde = t * t, 2 * t, 2.0
    f, df, ddf = env * v, (de * v + env * d) * inv, (dde * v + 2 * de * d + env * dd) * inv * inv
    if bfs:
        a = conic * curvature * curvature
        b = (1 + conic) * curvature * curvature
        u, w = 1 - a * r2, 1 - b * r2
        proj = np.sqrt(u / w)
        log_d = 0.5 * (b / w - a / u)
        log_dd = 0.5 * ((b / w) ** 2 - (a / u) ** 2)
        ddf = proj * (ddf + 2 * log_d * df + (log_d * log_d + log_dd) * f)
        df, f = proj * (df + log_d * f), proj * f
    return f, 2 * x * df, 2 * y * df, 2 * df + 4 * x * x * ddf, 4 * x * y * ddf, 2 * df + 4 * y * y * ddf
