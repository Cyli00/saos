"""矩形网格上一格的张量积 Hermite 插值及其一、二阶导数。"""

import math

import numpy as np
from numba import njit

from .surface_layout import COEFF, COUNT

GRID = -5
HEADER = 7
LINEAR_GRADIENT = 3
_JIT = dict(cache=True, error_model="numpy", nogil=True)


_HERMITE = ((1, 0, 0, 0), (0, 0, 1, 0), (-3, 3, -2, -1), (2, -2, 1, 1))
_CORNERS = ((0, 0), (1, 0), (1, 1), (0, 1))
_COEFFICIENTS = np.asarray([[_HERMITE[i][x+sx]*_HERMITE[j][y+sy]
                             for sx, sy in ((0, 0), (2, 0), (0, 2), (2, 2)) for x, y in _CORNERS]
                            for i in range(4) for j in range(4)], dtype=np.float64)


@njit(**_JIT)
def _bicubic(row, corners, u, v, dx, dy, column):
    data = np.empty(16)
    scale = (1., dx, dy, dx*dy)
    for derivative in range(4):
        for k in range(4):
            index = corners[k]+derivative
            value = row[index] if column < 0 else 1.*(column == index)
            data[4*derivative+k] = value*scale[derivative]
    f = fx = fy = fxx = fxy = fyy = 0.
    coeff = np.empty(4)
    for i in range(3, -1, -1):
        for j in range(4):
            value = 0.
            for k in range(16):
                value += _COEFFICIENTS[4*i+j, k]*data[k]
            coeff[j] = value
        a, b, c, d = coeff
        fxx = u*fxx + 2*fx
        fxy = u*fxy + fy
        fyy = u*fyy + 6*d*v + 2*c
        fx = u*fx + f
        fy = u*fy + (3*d*v + 2*c)*v + b
        # 常数项在外层累加后加入；矢高差分得到的近轴曲率对这一位舍入敏感。
        f = u*f + ((d*v+c)*v+b)*v + a
    return f, fx/dx, fy/dy, fxx/(dx*dx), fxy/(dx*dy), fyy/(dy*dy), fxy/(dx*dy), fx/dx, fy/dy


@njit(**_JIT)
def parts(row, x, y, column):
    start = COEFF + int(row[COUNT])
    nx, ny = int(row[start]), int(row[start+1])
    dx, dy = row[start+2], row[start+3]
    u = (x-row[start+4])/dx + .5*(nx-1)
    v = (y-row[start+5])/dy + .5*(ny-1)
    mode = int(row[start+6])
    if mode == 2:
        outside = u < -.5 or u >= nx-.5 or v <= -.5 or v > ny-.5
    else:
        outside = u < -1e-13 or u > (nx-1)*(1.+.5e-6) or v < -(ny-1)*.5e-6 or v > ny-1+1e-13
    if outside:
        return 0., 0., 0., 0., 0., 0., 0., 0., 0.
    first = start + HEADER
    if mode == 2:
        node_y = max(0, min(ny-1, int(math.ceil(ny-1.5-v))))
        node_x = max(0, min(nx-1, int(math.floor(u+.5))))
        point = first + 4*(node_y*nx+node_x)
        if column < 0:
            return row[point], row[point+1], row[point+2], 0., 0., 0., 0., 0., 0.
        return 1.0 * (column == point), 1.0 * (column == point+1), 1.0 * (column == point+2), 0., 0., 0., 0., 0., 0.
    ix = max(0, min(int(math.floor(u)), nx-2))
    iy = max(0, min(ny-2-int(math.floor(.5*(ny-1) - (y-row[start+5])/dy)), ny-2))
    tx = ((x-row[start+4]) - (ix*dx - .5*(nx-1)*dx))/dx
    ty = ((y-row[start+5]) - (iy*dy - .5*(ny-1)*dy))/dy
    bottom = first + 4*((ny-1-iy)*nx + ix)
    top = bottom - 4*nx
    corners = (bottom, bottom+4, top+4, top)
    if mode in (1, LINEAR_GRADIENT):
        weights = ((1.-tx)*(1.-ty), tx*(1.-ty), tx*ty, (1.-tx)*ty)
        wx = ((ty-1.)/dx, (1.-ty)/dx, ty/dx, -ty/dx)
        wy = ((tx-1.)/dy, -tx/dy, tx/dy, (1.-tx)/dy)
        f = fx = fy = nx1 = ny1 = xx = xy = yx = yy = 0.
        for k in range(4):
            index = corners[k]
            value = row[index] if column < 0 else 1.*(column == index)
            sx = row[index+1] if column < 0 else 1.*(column == index+1)
            sy = row[index+2] if column < 0 else 1.*(column == index+2)
            f += weights[k]*value
            fx += wx[k]*value
            fy += wy[k]*value
            nx1 += weights[k]*sx
            ny1 += weights[k]*sy
            xx += wx[k]*sx
            xy += wx[k]*sy
            yx += wy[k]*sx
            yy += wy[k]*sy
        if mode == LINEAR_GRADIENT:
            if column < 0:
                mixed = (row[bottom]-row[bottom+4]+row[top+4]-row[top])/(dx*dy)
            else:
                mixed = (1.*(column == bottom)-1.*(column == bottom+4)+1.*(column == top+4)-1.*(column == top))/(dx*dy)
            return f, fx, fy, 0., mixed, 0., mixed, fx, fy
        return f, nx1, ny1, xx, xy, yy, yx, fx, fy
    return _bicubic(row, corners, tx, ty, dx, dy, column)


@njit(**_JIT)
def evaluate(row, x, y, column):
    return parts(row, x, y, column)[:6]
