"""同心分区二元面的矢高与含级次的相位（波数），以及波带片的几何厚度。"""

import numpy as np
from numba import njit

from .surface_layout import BASIS, COEFF, OFFSET_X, OFFSET_Y, RADIUS

BINARY3, BINARY4, ZONEPLATE = -9, -10, -11
_JIT = dict(cache=True, nogil=True, error_model="numpy")


@njit(**_JIT)
def _radius(p, kind, j):
    if kind == BINARY3:
        return p[2+j]
    return p[12+j*(4+int(p[1].real)+int(p[2].real))]


@njit(**_JIT)
def _zone(row, p, kind, j, t, phase):
    radius = _radius(p, kind, j)
    if kind == BINARY3:
        c = row[OFFSET_X] if j == 0 else (0.*p[0] if p[0] == 0. else 1./p[0])
        k = row[OFFSET_Y] if j == 0 else p[1]
        n = int(p[12].real)
        start, stride = 13+2*j+int(phase), 4
        scale = 1./(radius*radius) if phase else 1.
        order = p[4+j]
    else:
        na, np_ = int(p[1].real), int(p[2].real)
        pos = 12+j*(4+na+np_)
        c = 0.*p[pos+1] if p[pos+1] == 0. else 1./p[pos+1]
        k, order = p[pos+2], p[pos+3]
        n = np_ if phase else na
        start, stride = pos+4+(na if phase else 0), 1
        scale = 1./(radius*radius)
    u = t*scale
    value = slope = u*0. + p[0]*0.
    for i in range(n-1, -1, -1):
        value = value*u + p[start+i*stride]
        slope = slope*u + value
    if phase:
        factor = order/(2.*np.pi)
        return value*u*factor, slope*(2.*scale*factor)
    root = np.sqrt(1.-(1.+k)*c*c*t)
    return value*u+c*t/(1.+root), slope*(2.*scale)+c/root


@njit(**_JIT)
def _profile(row, x, y, diffraction, continuous_phase):
    p = row[COEFF:]
    kind = int(row[BASIS].real)
    t = x*x+y*y
    count = 2 if kind == BINARY3 else int(p[0].real)
    offset = t*0. + p[0]*0.
    j = 0
    while j+1 < count:
        radius = _radius(p, kind, j)
        boundary = radius*radius
        if t.real <= boundary.real:
            break
        if kind != BINARY3 or p[7].real == 0 or continuous_phase:
            lo, _ = _zone(row, p, kind, j, boundary, diffraction)
            hi, _ = _zone(row, p, kind, j+1, boundary, diffraction)
            offset += lo-hi
        j += 1
    value, slope = _zone(row, p, kind, j, t, diffraction)
    return value+offset, slope*x, slope*y


@njit(**_JIT)
def sag(row, x, y):
    if row[BASIS].real == ZONEPLATE:
        p = row[COEFF:]
        t = x*x + y*y
        radius = np.sqrt(t) if t.real else t*0.
        u = radius/p[1]
        zero = u*0. + row[RADIUS]*0.
        # 失败光线的坐标是 NaN，int(NaN) 在 Numba 里没有定义，会按越界下标读内存
        if not np.isfinite(u.real):
            return zero, zero, zero
        i = int(u.real)
        if i >= int(p[12].real):
            return zero, zero, zero
        high = p[13+i]*row[RADIUS]
        if not p[0].real:
            return high, zero, zero
        low = p[12+i]*row[RADIUS] if i else zero
        value = low+(high-low)*(u-i)
        if radius.real == 0.:
            return value, zero, zero
        slope = (high-low)/(p[1]*radius)
        return value, slope*x, slope*y
    return _profile(row, x, y, False, False)


@njit(**_JIT)
def phase(row, x, y, continuous=False):
    if row[BASIS].real == ZONEPLATE:
        zero = x*0. + y*0. + row[RADIUS]*0.
        return zero, zero, zero
    # 二元三型 break=1 时 SPHS 去掉边界常量，光线光程仍累加连续相位。
    return _profile(row, x, y, True, continuous)
