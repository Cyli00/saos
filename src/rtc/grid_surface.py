"""矩形网格上一格的张量积 Hermite 插值及其一、二阶导数。"""

import math

from numba import njit

from .surface_layout import COEFF, COUNT

GRID = -5
HEADER = 7
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _weights(i, t, h):
    t2 = t*t
    if i == 0:
        return (1.+2.*t)*(1.-t)**2, (6.*t2-6.*t)/h, (12.*t-6.)/(h*h)
    if i == 1:
        return t2*(3.-2.*t), (6.*t-6.*t2)/h, (6.-12.*t)/(h*h)
    if i == 2:
        return t*(1.-t)**2*h, 1.-4.*t+3.*t2, (6.*t-4.)/h
    return t2*(t-1.)*h, 3.*t2-2.*t, (6.*t-2.)/h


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
    ix, iy = max(0, min(int(math.floor(u)), nx-2)), max(0, min(int(math.floor(v)), ny-2))
    first = start + HEADER
    if mode == 1:
        # 原生双线性矢高先减所在格的低边，再积四角权重；近轴二次差分能分辨末位。
        iy = max(0, min(ny-2-int(math.floor(.5*(ny-1) - (y-row[start+5])/dy)), ny-2))
        tx = ((x-row[start+4]) - (ix*dx - .5*(nx-1)*dx))/dx
        ty = ((y-row[start+5]) - (iy*dy - .5*(ny-1)*dy))/dy
        bottom = first + 4*((ny-1-iy)*nx + ix)
        top = bottom - 4*nx
        corners = (bottom, bottom+4, top+4, top)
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
        return f, nx1, ny1, xx, xy, yy, yx, fx, fy
    if mode == 2:
        node_y = max(0, min(ny-1, int(math.ceil(ny-1.5-v))))
        node_x = max(0, min(nx-1, int(math.floor(u+.5))))
        point = first + 4*(node_y*nx+node_x)
        if column < 0:
            return row[point], row[point+1], row[point+2], 0., 0., 0., 0., 0., 0.
        return 1.0 * (column == point), 1.0 * (column == point+1), 1.0 * (column == point+2), 0., 0., 0., 0., 0., 0.
    f = fx = fy = fxx = fxy = fyy = 0.
    for j in range(4):
        wy, gy, hy = _weights(j, v-iy, dy)
        line = (ny-1-iy-j%2)*nx + ix
        for i in range(4):
            index = first + 4*(line+i%2) + i//2 + 2*(j//2)
            value = row[index] if column < 0 else 1.0 * (index == column)
            wx, gx, hx = _weights(i, u-ix, dx)
            f += value*wx*wy
            fx += value*gx*wy
            fy += value*wx*gy
            fxx += value*hx*wy
            fxy += value*gx*gy
            fyy += value*wx*hy
    return f, fx, fy, fxx, fxy, fyy, fxy, fx, fy


@njit(**_JIT)
def evaluate(row, x, y, column):
    return parts(row, x, y, column)[:6]
