"""探测光线与导引波面交点的光程，及采样网格映射的面积权重。"""

import numpy as np


def reference_path(x, y, u, v, pilots, *, direction=None):
    """以顶点切平面为零的导引参考光程。u、v 为出射光线回溯到切平面的交点。"""
    px, py = pilots
    cx, cy = ((1/complex(p.position, p.rayleigh)).real for p in pilots)
    if direction is not None and cx == cy:
        l, m, n = direction
        dot = n + cx*(u*l+v*m)
        square = (u*u+v*v)*cx*cx
        discriminant = dot*dot-square
        if np.any(discriminant < 0):
            raise NotImplementedError("a POP probing ray misses the pilot reference sphere")
        sphere = cx*(u*u+v*v)/(dot+np.sqrt(discriminant))
    else:
        sphere = (u*u*cx + v*v*cy)/(1+np.sqrt(1+(u*cx)**2+(v*cy)**2))
    return sphere + .5*(x*x*(1/px.reference_radius-cx) + y*y*(1/py.reference_radius-cy))


def sample_area_ratio(u, v, dx, dy):
    """按 OpticStudio 的两个轴向像元伸缩量相乘；仅保留各自方向上的导数。"""
    return np.gradient(u, dx, axis=1)*np.gradient(v, dy, axis=0)
