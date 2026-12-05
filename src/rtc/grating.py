"""椭圆及变线距光栅的面形和相位，单位分别为镜头长度和波。"""

import numpy as np
from numba import njit

from . import polynomial

ELLIPTICAL1, ELLIPTICAL2, VARIABLE = 20, 21, 22
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def sag(kind, x, y, params):
    if kind == VARIABLE:
        return 0.0, 0.0, 0.0
    a, b, c = params[2:5]
    r2 = (a * x) ** 2 + (b * y) ** 2
    root = np.sqrt(1 - r2)
    z = c * r2 / (1 + root)
    gx, gy = c * a * a * x / root, c * b * b * y / root
    count = int(params[12].real)
    if count:
        dz, dx, dy = polynomial.xy(params[14 : 14 + count], x, y, params[13])
        z, gx, gy = z + dz, gx + dx, gy + dy
    return z, gx, gy


@njit(**_JIT)
def _frequency(y, params):
    t = params[0]
    departure = 0.0
    for j in range(9, 4, -1):
        departure = (departure + params[j]) * y
    return 1000 * t / (1 + t * departure)


@njit(**_JIT)
def phase(kind, x, y, params):
    if kind == ELLIPTICAL1:
        # SPHS 的五点 Boole 积分与光线使用的端点频率分别计算。
        f = _frequency(y, params)
        integral = (
            y / 90 * (7 * (_frequency(0.0, params) + f) + 32 * (_frequency(y / 4, params) + _frequency(3 * y / 4, params)) + 12 * _frequency(y / 2, params))
        )
        return integral, 0.0, f
    if kind == ELLIPTICAL2:
        z, gx, gy = sag(kind, x, y, params)
        theta = params[5] * np.pi / 180
        along_y = 1000 * params[0] * np.cos(theta)
        along_z = -1000 * params[0] * np.sin(theta)
        # PLEN 采用投影周期，SPHS 则返回 1000*T*(y*cos - z*sin)。
        return 1000 * params[0] * y / np.cos(theta), along_z * gx, along_y + along_z * gy
    focal, alpha, beta, wavelength = params[1:5]
    if wavelength == 0 or focal == 0:
        return 0.0, 0.0, 0.0
    ra = np.sqrt(y * y + focal * focal - 2 * focal * y * alpha)
    rb = np.sqrt(y * y + focal * focal - 2 * focal * y * beta)
    unit = 1000 / wavelength
    return unit * 2 * focal * y * (beta - alpha) / (ra + rb), 0.0, unit * ((focal * beta - y) / rb - (focal * alpha - y) / ra)
