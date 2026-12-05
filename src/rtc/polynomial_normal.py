"""Polynomial 面用于折射的法线取自迭代中间点，求交仍使用实际矢高。"""

import math

import numpy as np
from numba import njit


@njit(cache=True, nogil=True, error_model="numpy")
def _axis(coeffs, start, x):
    r = x * x
    z = g = 0. * x
    for j in range(3, -1, -1):
        c = coeffs[start + 2*j + 1]
        z = r*z + c
        g = r*g + (2*j + 2)*c
    return z*r, g*x


@njit(cache=True, nogil=True, error_model="numpy")
def _normal(coeffs, x, y, z, l, m, n):
    # 每两步刷新一次坡度；收敛时保留本轮起点的坡度。与交点处梯度可明显不同。
    if n.real < 0.:
        l, m, n = -l, -m, -n
    t = -(x*l + y*m + z*n)
    x, y, z = x+t*l, y+t*m, z+t*n
    previous = 0.*x
    scale = 1.+previous
    for cycle in range(64):
        sx, gx = _axis(coeffs, 0, x)
        sy, gy = _axis(coeffs, 16, y)
        denominator = 1. - (gx*l + gy*m)/n
        step = (sx+sy-z)/denominator
        if cycle and previous.real != 0.:
            scale *= 1. + step/previous
        distance = scale*step
        x, y, z = x+l*distance, y+m*distance, z+n*distance
        sx, _ = _axis(coeffs, 0, x)
        sy, _ = _axis(coeffs, 16, y)
        correction = (sx+sy-z)/denominator
        if abs((correction/n).real) < 1e-10:
            return gx, gy
        if cycle and step.real != 0.:
            scale *= 1. + correction/step
        distance = scale*correction
        if not math.isfinite(distance.real):
            break
        x, y, z = x+l*distance, y+m*distance, z+n*distance
        previous = correction
    return x*math.nan, y*math.nan


@njit(cache=True, nogil=True, error_model="numpy")
def slopes(coeffs, start, x, y, z, l, m, n, tangents, dvz, first, end, variables, columns, weights):
    gx, gy = _normal(coeffs, x, y, z, l, m, n)
    result = np.empty((len(tangents), 2))
    h = 1e-24
    for j in range(len(tangents)):
        changed = coeffs.astype(np.complex128)
        for link in range(first, end):
            col = columns[link] - start
            if variables[link] == j and 0 <= col < len(changed):
                changed[col] += (1j*h)*weights[link]
        dx, dy, dz, dl, dm, dn = tangents[j, :6]
        ax, ay = _normal(changed, x+1j*h*dx, y+1j*h*dy, z+1j*h*(dz-dvz[j]),
                         l+1j*h*dl, m+1j*h*dm, n+1j*h*dn)
        result[j, 0], result[j, 1] = ax.imag/h, ay.imag/h
    return gx, gy, result
