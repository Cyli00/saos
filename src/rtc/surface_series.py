"""扩展面参数存放在基本参数行尾部；连续参数的 AD 链接直接使用行内偏移。"""

import math

from numba import njit

from . import forbes

BASIS, RADIUS, COEFF = 82, 83, 84
ODD, EVEN, XY, QBFS, QCON = range(1, 6)
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _radial(row, x, y, term):
    radius = row[RADIUS]
    u, v = x / radius, y / radius
    r2 = u * u + v * v
    even = row[BASIS] == EVEN
    t = r2 if even else math.sqrt(r2)
    if term >= 0:
        n = term + 1
        f = t ** n
        d = n * t ** (n - 1)
        dd = n * (n - 1) * t ** (n - 2) if n > 1 else 0.0
    else:
        f = d = dd = 0.0
        for i in range(len(row) - 1, COEFF - 1, -1):
            dd = dd * t + 2.0 * d
            d = d * t + f + row[i]
            f = (f + row[i]) * t
    if even:
        g = 2.0 * d
        h = 4.0 * dd
    elif t > 0:
        g = d / t
        h = (dd - g) / r2
    else:
        g, h = dd, 0.0
    inv = 1.0 / radius
    return f, g*u*inv, g*v*inv, (g+h*u*u)*inv*inv, h*u*v*inv*inv, (g+h*v*v)*inv*inv


@njit(**_JIT)
def _xy(row, x, y, term):
    radius = row[RADIUS]
    u, v = x / radius, y / radius
    f = dx = dy = dxx = dxy = dyy = 0.0
    i, degree = 0, 1
    count = len(row) - COEFF
    while i < count:
        for j in range(min(degree + 1, count - i)):
            a, b = degree - j, j
            c = row[COEFF + i] if term < 0 else (1.0 if i == term else 0.0)
            i += 1
            if c == 0:
                continue
            f += c * u ** a * v ** b
            if a:
                dx += a*c * u ** (a-1) * v ** b
            if b:
                dy += b*c * u ** a * v ** (b-1)
            if a > 1:
                dxx += a*(a-1)*c * u ** (a-2) * v ** b
            if a and b:
                dxy += a*b*c * u ** (a-1) * v ** (b-1)
            if b > 1:
                dyy += b*(b-1)*c * u ** a * v ** (b-2)
        degree += 1
    inv = 1.0 / radius
    return f, dx*inv, dy*inv, dxx*inv*inv, dxy*inv*inv, dyy*inv*inv


@njit(**_JIT)
def evaluate(row, x, y, term=-1):
    """返回附加矢高、两项梯度和三项 Hessian；指定项号时求该项的系数偏导。"""
    if row[BASIS] in (QBFS, QCON):
        return forbes.departure(row[COEFF:], row[BASIS] == QBFS, term, x, y, row[RADIUS], row[2], row[3])
    if row[BASIS] == XY:
        return _xy(row, x, y, term)
    return _radial(row, x, y, term)


@njit(**_JIT)
def derivative(row, col, x, y):
    if row[BASIS] in (QBFS, QCON) and col in (2, 3, RADIUS):
        step = 1e-25j
        c, k, r = complex(row[2]), complex(row[3]), complex(row[RADIUS])
        f, dx, dy, _, _, _ = forbes.departure(row[COEFF:], row[BASIS] == QBFS, -1, x, y,
                                               r + (step if col == RADIUS else 0),
                                               c + (step if col == 2 else 0), k + (step if col == 3 else 0))
        return f.imag / step.imag, dx.imag / step.imag, dy.imag / step.imag
    if col == RADIUS:
        _, dx, dy, dxx, dxy, dyy = evaluate(row, x, y)
        scale = -1.0 / row[RADIUS]
        return scale*(x*dx+y*dy), scale*(dx+x*dxx+y*dxy), scale*(dy+x*dxy+y*dyy)
    return evaluate(row, x, y, col - COEFF)[:3]
