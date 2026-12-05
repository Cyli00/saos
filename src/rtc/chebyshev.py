"""Chebyshev 面的张量积级数，逐轴 Clenshaw 同时递推一、二阶导数。"""

import math

import numpy as np
from numba import njit

_JIT = dict(cache=True, error_model="numpy", nogil=True)


def settings(params):
    """按 LDE 参数顺序返回 (X 阶、Y 阶、X 归一化长度、Y 归一化长度)。"""
    nx, ny = params.get(1, 1), params.get(2, 1)
    if not all(1 <= n <= 14 and int(n) == n for n in (nx, ny)):
        raise ValueError("Chebyshev X and Y orders must be integers in [1, 14]")
    rx, ry = (params.get(n, 1.0) for n in (3, 4))
    if not all(math.isfinite(r) and r > 0.0 for r in (rx, ry)):
        raise NotImplementedError("Chebyshev requires positive finite X and Y normalization lengths")
    return int(nx), int(ny), rx, ry


@njit(**_JIT)
def _clenshaw(coefficients, u):
    b1 = b2 = d1 = d2 = h1 = h2 = 0.0
    for j in range(len(coefficients) - 1, 0, -1):
        b = coefficients[j] + 2 * u * b1 - b2
        d = 2 * b1 + 2 * u * d1 - d2
        h = 4 * d1 + 2 * u * h1 - h2
        b2, b1 = b1, b
        d2, d1 = d1, d
        h2, h1 = h1, h
    return coefficients[0] + u * b1 - b2, b1 + u * d1 - d2, 2 * d1 + u * h1 - h2


@njit(**_JIT)
def evaluate(coefs, order_x, order_y, norm_x, norm_y, x, y, term=-1):
    """附加矢高、梯度、Hessian；term 从零开始，指定时返回单个系数的响应。"""
    u, v = x / norm_x, y / norm_y
    x_row = np.empty(order_x + 1)
    rows = np.empty((3, order_y + 1))
    center = 0.0
    for j in range(order_y + 1):
        for i in range(order_x + 1):
            slot = j * (order_x + 1) + i - 1
            if slot < 0:
                a = 0.0
            elif term < 0:
                a = coefs[slot]
            else:
                a = 1.0 if slot == term else 0.0
            x_row[i] = a
            if i % 2 == 0 and j % 2 == 0:
                center += a if (i + j) % 4 == 0 else -a
        rows[0, j], rows[1, j], rows[2, j] = _clenshaw(x_row, u)
    value, dv, dvv = _clenshaw(rows[0], v)
    du, duv, _ = _clenshaw(rows[1], v)
    duu = _clenshaw(rows[2], v)[0]
    scale = norm_x * norm_y
    return scale * (value - center), norm_y * du, norm_x * dv, norm_y / norm_x * duu, duv, norm_x / norm_y * dvv


@njit(**_JIT)
def normalization_derivative(coefs, order_x, order_y, norm_x, norm_y, x, y, x_axis):
    """对某一归一化长度求偏导，含长度改变对矢高尺度及归一化坐标的作用。"""
    z, gx, gy, gxx, gxy, gyy = evaluate(coefs, order_x, order_y, norm_x, norm_y, x, y)
    if x_axis:
        u = x / norm_x
        return z / norm_x - u * gx, -u * gxx, gy / norm_x - u * gxy
    v = y / norm_y
    return z / norm_y - v * gy, gx / norm_y - v * gxy, -v * gyy
