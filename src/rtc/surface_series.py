"""扩展面参数存放在基本参数行尾部；连续参数的 AD 链接直接使用行内偏移。"""

import math

from numba import njit

from . import chebyshev, facets, forbes, freeform, grid_surface, implicit, ruled_grating, sampled, zernike_sag

from .surface_layout import BASIS, RADIUS, OFFSET_X, OFFSET_Y, EXTRAPOLATE, OBSCURATION, COUNT, COEFF

CHEBYSHEV = 13
HOLOGRAM1, HOLOGRAM2 = 14, 15
FRINGE_PHASE, STANDARD_PHASE, ABSOLUTE_XY = -1, -2, -3
ODD, EVEN, XY, QBFS, QCON, FRINGE, STANDARD, ANNULAR, TOROIDAL = range(1, 10)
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
        f = t**n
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
    return f, g * u * inv, g * v * inv, (g + h * u * u) * inv * inv, h * u * v * inv * inv, (g + h * v * v) * inv * inv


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
            f += c * u**a * v**b
            if a:
                dx += a * c * u ** (a - 1) * v**b
            if b:
                dy += b * c * u**a * v ** (b - 1)
            if a > 1:
                dxx += a * (a - 1) * c * u ** (a - 2) * v**b
            if a and b:
                dxy += a * b * c * u ** (a - 1) * v ** (b - 1)
            if b > 1:
                dyy += b * (b - 1) * c * u**a * v ** (b - 2)
        degree += 1
    inv = 1.0 / radius
    return f, dx * inv, dy * inv, dxx * inv * inv, dxy * inv * inv, dyy * inv * inv


@njit(**_JIT)
def _zernike(row, x, y, term):
    end = COEFF + int(row[COUNT])
    table = row[end:] if row[BASIS] == ANNULAR else row[:0]
    radius = row[RADIUS]
    basis = row[BASIS]
    if basis == FRINGE_PHASE:
        # 真机在追迹与光程计算中把 Fringe Phase 的半径放大一百万分之一。
        radius *= 1.000001
    extrapolate = row[EXTRAPOLATE] != 0
    result = zernike_sag.evaluate(
        row[COEFF:end], x - row[OFFSET_X], y - row[OFFSET_Y], radius, basis in (FRINGE, FRINGE_PHASE), extrapolate, row[OBSCURATION], table, term
    )
    if basis == STANDARD_PHASE and not extrapolate:
        # 圆周上的相位和偏转分开判定：偏转先乘半径倒数，(3,4)/5 与 (5,0)/5 的舍入不同。
        inv = 1.0 / radius
        u, v = x * inv, y * inv
        if u * u + v * v > 1.0:
            return result[0], 0.0, 0.0, 0.0, 0.0, 0.0
    return result


@njit(**_JIT)
def evaluate(row, x, y, term=-1):
    """返回附加矢高、两项梯度和三项 Hessian；指定项号时求该项的系数偏导。"""
    if row[BASIS] == sampled.COSINE:
        return sampled.odd_cosine(row, x, y, -1)
    if row[BASIS] == sampled.SPLINE:
        return sampled.spline(row, x, y, term)
    if row[BASIS] == sampled.PERIODIC:
        return sampled.periodic(row, x, y)
    if row[BASIS] == grid_surface.GRID:
        grid = grid_surface.evaluate(row, x, y, COEFF + term if term >= 0 else -1)
        count = int(row[COUNT])
        if count and term < count:
            z = _zernike(row, x, y, term)
            return z[0]+grid[0], z[1]+grid[1], z[2]+grid[2], z[3]+grid[3], z[4]+grid[4], z[5]+grid[5]
        return grid
    if row[BASIS] >= facets.EXTENDED:
        return facets.evaluate(row, x, y)
    if row[BASIS] >= ruled_grating.RADIAL or row[BASIS] <= ruled_grating.zoned.BINARY3:
        return ruled_grating.evaluated(row, x, y, False)
    if row[BASIS] in (freeform.OFFAXIS, freeform.QFREE, freeform.QFREE_INTERCEPT):
        return freeform.evaluate(row, x, y)
    if row[BASIS] == CHEBYSHEV:
        return chebyshev.evaluate(row[COEFF:], int(row[COUNT]), int(row[RADIUS]), row[OFFSET_X], row[OFFSET_Y], x, y, term)
    if row[BASIS] in (HOLOGRAM1, HOLOGRAM2):
        beams = row[COEFF:]
        c, k, second = row[OFFSET_X], row[OFFSET_Y], row[BASIS] == HOLOGRAM2
        f, dx, dy = implicit.hologram(x, y, c, k, beams, second)
        _, ax, ay = implicit.hologram(x + 1e-24j, y, c, k, beams, second)
        _, _, by = implicit.hologram(x, y + 1e-24j, c, k, beams, second)
        return f, dx, dy, ax.imag * 1e24, ay.imag * 1e24, by.imag * 1e24
    if row[BASIS] in (FRINGE, STANDARD, ANNULAR, TOROIDAL, FRINGE_PHASE, STANDARD_PHASE):
        f, dx, dy, dxx, dxy, dyy = _zernike(row, x, y, term)
        if row[BASIS] == TOROIDAL and term < 0:
            base = row[COEFF + int(row[COUNT]) :]
            z, zx, zy = implicit.torus(x, y, base)
            _, ax, ay = implicit.torus(x + 1e-24j, y, base)
            _, _, by = implicit.torus(x, y + 1e-24j, base)
            return f + z, dx + zx, dy + zy, dxx + ax.imag * 1e24, dxy + ay.imag * 1e24, dyy + by.imag * 1e24
        return f, dx, dy, dxx, dxy, dyy
    if row[BASIS] in (implicit.SUPERCONIC, implicit.CONJUGATE, implicit.IRREGULAR):
        return implicit.evaluate(int(row[BASIS]), x, y, row[OFFSET_X], row[OFFSET_Y], row[RADIUS], row[COEFF:])
    if row[BASIS] in (QBFS, QCON):
        return forbes.departure(row[COEFF:], row[BASIS] == QBFS, term, x, y, row[RADIUS], row[2], row[3])
    if row[BASIS] == ABSOLUTE_XY:
        f, dx, dy, dxx, dxy, dyy = _xy(row, abs(x), abs(y), term)
        sx = -1.0 if x < 0 else 1.0
        sy = -1.0 if y < 0 else 1.0
        return f, sx * dx, sy * dy, dxx, sx * sy * dxy, dyy
    if row[BASIS] == XY:
        return _xy(row, x, y, term)
    return _radial(row, x, y, term)


@njit(**_JIT)
def derivative(row, col, x, y):
    if row[BASIS] == sampled.PERIODIC:
        return sampled.periodic_derivative(row, x, y, col)
    if row[BASIS] == sampled.COSINE:
        return sampled.odd_cosine(row, x, y, col)[:3]
    if row[BASIS] == grid_surface.GRID:
        if col >= COEFF:
            return evaluate(row, x, y, col-COEFF)[:3]
        _, dx, dy, dxx, dxy, dyy = _zernike(row, x, y, -1)
        if col == OFFSET_X:
            return -dx, -dxx, -dxy
        if col == OFFSET_Y:
            return -dy, -dxy, -dyy
        u, v = x-row[OFFSET_X], y-row[OFFSET_Y]
        r = row[RADIUS]
        return -(u*dx+v*dy)/r, -(dx+u*dxx+v*dxy)/r, -(dy+u*dxy+v*dyy)/r
    if row[BASIS] >= facets.EXTENDED:
        return facets.derivative(row, col, x, y)
    if row[BASIS] >= ruled_grating.RADIAL or row[BASIS] <= ruled_grating.zoned.BINARY3:
        return ruled_grating.derivative(row, col, x, y, False)
    if row[BASIS] in (freeform.OFFAXIS, freeform.QFREE, freeform.QFREE_INTERCEPT):
        return freeform.derivative(row, col, x, y)
    if row[BASIS] == CHEBYSHEV and col in (OFFSET_X, OFFSET_Y):
        return chebyshev.normalization_derivative(row[COEFF:], int(row[COUNT]), int(row[RADIUS]), row[OFFSET_X], row[OFFSET_Y], x, y, col == OFFSET_X)
    if row[BASIS] in (HOLOGRAM1, HOLOGRAM2):
        values = row.astype("complex128")
        values[col] += 1e-24j
        f, dx, dy = implicit.hologram(x, y, values[OFFSET_X], values[OFFSET_Y], values[COEFF:], row[BASIS] == HOLOGRAM2)
        return f.imag * 1e24, dx.imag * 1e24, dy.imag * 1e24
    if row[BASIS] == TOROIDAL:
        end = COEFF + int(row[COUNT])
        if col >= end:
            base = row[end:].astype("complex128")
            base[col - end] += 1e-24j
            f, dx, dy = implicit.torus(x, y, base)
            return f.imag * 1e24, dx.imag * 1e24, dy.imag * 1e24
    if row[BASIS] in (implicit.SUPERCONIC, implicit.CONJUGATE, implicit.IRREGULAR):
        values = row.astype("complex128")
        values[col] += 1e-24j
        f, dx, dy = implicit.gradient(int(row[BASIS]), x, y, values[OFFSET_X], values[OFFSET_Y], values[RADIUS], values[COEFF:])
        return f.imag * 1e24, dx.imag * 1e24, dy.imag * 1e24
    if row[BASIS] in (QBFS, QCON) and col in (2, 3, RADIUS):
        step = 1e-25j
        c, k, r = complex(row[2]), complex(row[3]), complex(row[RADIUS])
        f, dx, dy, _, _, _ = forbes.departure(
            row[COEFF:], row[BASIS] == QBFS, -1, x, y, r + (step if col == RADIUS else 0), c + (step if col == 2 else 0), k + (step if col == 3 else 0)
        )
        return f.imag / step.imag, dx.imag / step.imag, dy.imag / step.imag
    if col in (OFFSET_X, OFFSET_Y, RADIUS):
        if row[BASIS] == TOROIDAL:
            _, dx, dy, dxx, dxy, dyy = _zernike(row, x, y, -1)
        else:
            _, dx, dy, dxx, dxy, dyy = evaluate(row, x, y)
        if col == OFFSET_X:
            return -dx, -dxx, -dxy
        if col == OFFSET_Y:
            return -dy, -dxy, -dyy
        x, y = x - row[OFFSET_X], y - row[OFFSET_Y]
        scale = -1.0 / row[RADIUS]
        return scale * (x * dx + y * dy), scale * (dx + x * dxx + y * dxy), scale * (dy + x * dxy + y * dyy)
    return evaluate(row, x, y, col - COEFF)[:3]


@njit(**_JIT)
def gradient(row, x, y):
    if row[BASIS] >= facets.EXTENDED:
        return facets.gradient(row, x, y)
    if row[BASIS] >= ruled_grating.RADIAL or row[BASIS] <= ruled_grating.zoned.BINARY3:
        return ruled_grating.sag(row, x, y)
    if row[BASIS] in (freeform.OFFAXIS, freeform.QFREE, freeform.QFREE_INTERCEPT):
        return freeform.gradient(row, x, y)
    if row[BASIS] == TOROIDAL:
        f, dx, dy, _, _, _ = _zernike(row, x, y, -1)
        z, zx, zy = implicit.torus(x, y, row[COEFF + int(row[COUNT]) :])
        return z + f, zx + dx, zy + dy
    if row[BASIS] in (implicit.SUPERCONIC, implicit.CONJUGATE, implicit.IRREGULAR):
        return implicit.gradient(int(row[BASIS]), x, y, row[OFFSET_X], row[OFFSET_Y], row[RADIUS], row[COEFF:])
    return evaluate(row, x, y)[:3]
