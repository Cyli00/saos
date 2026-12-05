"""用隐式面方程求顶点分支的矢高和法线，空间及系数导数沿同一个解传播。"""

import numpy as np
from numba import njit

SUPERCONIC, CONJUGATE, IRREGULAR = 10, 11, 12
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _power(params, start, t):
    value = deriv = 0.0
    for i in range(start + 2 * ((len(params) - 1 - start) // 2), start - 1, -2):
        deriv = deriv * t + value
        value = value * t + params[i]
    return value, deriv


@njit(**_JIT)
def _superconic(x, y, z, c, k, params):
    t = x * x + y * y + z * z
    u, du = _power(params, 0, t)
    v, dv = _power(params, 1, t)
    b = 1 + t * u
    ft = c + t * (2 * v + t * dv) - 2 * z * (u + t * du)
    return k * c * z * z - 2 * b * z + t * (c + t * v), 2 * x * ft, 2 * y * ft, 2 * (k * c * z - b + z * ft)


@njit(**_JIT)
def _conjugate(x, y, z, params):
    f = fx = fy = fz = 0.0
    for i in (0, 3):
        a, b, c = params[i : i + 3]
        norm = np.sqrt(a * a + b * b + c * c)
        length = np.sqrt((x - a) ** 2 + (y - b) ** 2 + (z - c) ** 2)
        sign = 1 if c.real > 0 else -1
        f += sign * (x * (x - 2 * a) + y * (y - 2 * b) + z * (z - 2 * c)) / (norm + length)
        fx += sign * (x - a) / length
        fy += sign * (y - b) / length
        fz += sign * (z - c) / length
    return f, fx, fy, fz


@njit(**_JIT)
def _irregular(x, y, z, c, k, semi, params):
    dx, dy, tx, ty, spherical, astig, coma, angle = params
    deg = np.pi / 180
    sx, cx = np.sin(tx * deg), np.cos(tx * deg)
    sy, cy = np.sin(ty * deg), np.cos(ty * deg)
    sa, ca = np.sin(angle * deg), np.cos(angle * deg)
    xx, yy = x - dx, y - dy
    a = cy * xx + sy * (sx * yy - cx * z)
    b = cx * yy + sx * z
    h = sy * xx + cy * (cx * z - sx * yy)
    r2 = a * a + b * b
    u, v = r2 / (semi * semi), (b * ca - a * sa) / semi
    root = np.sqrt(1 - (1 + k) * c * c * r2)
    sag = c * r2 / (1 + root) + spherical * u * u + astig * v * v + coma * u * v
    du, dv = (2 * spherical * u + coma * v) / (semi * semi), (2 * astig * v + coma * u) / semi
    za, zb = c * a / root + 2 * a * du - sa * dv, c * b / root + 2 * b * du + ca * dv
    return h - sag, sy - cy * za, -sx * (cy + sy * za) - cx * zb, cx * (cy + sy * za) - sx * zb


@njit(**_JIT)
def gradient(kind, x, y, c, k, semi, params):
    z = x * 0 + y * 0 + c * 0 + params.sum() * 0
    for i in range(40):
        if kind == SUPERCONIC:
            f, fx, fy, fz = _superconic(x, y, z, c, k, params)
        elif kind == CONJUGATE:
            f, fx, fy, fz = _conjugate(x, y, z, params)
        else:
            f, fx, fy, fz = _irregular(x, y, z, c, k, semi, params)
        dz = f / fz
        if i >= 2 and abs(dz) < 2e-15 * max(1.0, abs(z)):
            return z - dz, -fx / fz, -fy / fz
        z -= dz
    return z * np.nan, z * np.nan, z * np.nan


@njit(**_JIT)
def evaluate(kind, x, y, c, k, semi, params):
    f, dx, dy = gradient(kind, x, y, c, k, semi, params)
    step = 1e-24
    _, ax, ay = gradient(kind, x + 1j * step, y, c, k, semi, params)
    _, _, by = gradient(kind, x, y + 1j * step, c, k, semi, params)
    return f, dx, dy, ax.imag / step, ay.imag / step, by.imag / step


@njit(**_JIT)
def torus(x, y, base):
    c, k, radius = base[:3]
    y2 = y * y
    poly = slope = 0.0
    for i in range(len(base) - 1, 2, -1):
        slope = slope * y2 + poly + base[i]
        poly = (poly + base[i]) * y2
    root = np.sqrt(1 - (1 + k) * c * c * y2)
    h = c * y2 / (1 + root) + poly
    hy = y * (c / root + 2 * slope)
    if radius.real == 0:
        return h, x * 0, hy
    a = radius - h
    b = np.sqrt(a * a - x * x) * (1 if radius.real > 0 else -1)
    return h + x * x / (a + b), x / b, a * hy / b


@njit(**_JIT)
def hologram(x, y, c, k, beams, second):
    r2 = x * x + y * y
    root = np.sqrt(1 - (1 + k) * c * c * r2)
    z = c * r2 / (1 + root)
    zx, zy = c * x / root, c * y / root
    phase = gx = gy = 0.0
    for i in (0, 3):
        a, b, h = beams[i : i + 3]
        norm = np.sqrt(a * a + b * b + h * h)
        if norm.real > 1e8:
            path = -(x * a + y * b + z * h) / norm
            dx, dy = -(a + h * zx) / norm, -(b + h * zy) / norm
        else:
            length = np.sqrt((x - a) ** 2 + (y - b) ** 2 + (z - h) ** 2)
            path = (x * (x - 2 * a) + y * (y - 2 * b) + z * (z - 2 * h)) / (norm + length)
            dx, dy = (x - a + (z - h) * zx) / length, (y - b + (z - h) * zy) / length
        sign = -1 if second or i else 1
        phase, gx, gy = phase + sign * path, gx + sign * dx, gy + sign * dy
    scale = 2 * np.pi * 1000 / beams[6]
    return scale * phase, scale * gx, scale * gy
