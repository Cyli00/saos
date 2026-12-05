"""Fresnel 各型的基底矢高与刻面斜率。"""

import numpy as np
from numba import njit

from . import polynomial
from .surface_layout import BASIS, COEFF, EXTRAPOLATE, OFFSET_X, OFFSET_Y

EXTENDED, CYLINDER, GENERAL = 23, 24, 25
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _radial(c, k, terms, r2):
    root = np.sqrt(1.-(1.+k)*c*c*r2)
    value = slope = r2*0.+c*0.
    for j in range(len(terms)-1, -1, -1):
        value = value*r2+terms[j]
        slope = slope*r2+value
    return c*r2/(1.+root)+value*r2, c/root+2.*slope


@njit(**_JIT)
def gradient(row, x, y):
    p = row[COEFF:]
    kind = int(row[BASIS].real)
    u = x*0. if kind == CYLINDER else x
    r2 = u*u+y*y
    sag, slope = _radial(row[OFFSET_X], row[OFFSET_Y], p[:8], r2)
    if row[EXTRAPOLATE].real:
        return sag, u*slope, y*slope
    n = int(p[12].real)
    if kind == GENERAL:
        _, gx, gy = polynomial.xy(p[14:14+n], x, y, p[13])
        return sag, gx, gy
    _, facet = _radial(p[13], p[14], p[15:15+n], r2)
    slope = facet+slope if kind == EXTENDED else facet
    return sag, u*slope, y*slope


@njit(**_JIT)
def evaluate(row, x, y):
    f, dx, dy = gradient(row, x, y)
    _, ax, ay = gradient(row, x+1e-24j, y)
    _, _, by = gradient(row, x, y+1e-24j)
    return f, dx, dy, ax.imag*1e24, ay.imag*1e24, by.imag*1e24


@njit(**_JIT)
def derivative(row, col, x, y):
    values = row.astype("complex128")
    values[col] += 1e-24j
    z, dx, dy = gradient(values, x, y)
    return z.imag*1e24, dx.imag*1e24, dy.imag*1e24
