"""按探测光线的入、出射方向积分理想薄透镜的相位。"""

import numpy as np

from ..trace import lens_phase


def ideal_path(item, n1, n2, x, y, rays, before):
    """返回以轴上主光线为零的理想面光程，单位 mm。"""
    if item.focal == 0.:
        return np.zeros_like(x)
    if item.surface.params.get(2, 0) != 1:
        raise NotImplementedError("POP paraxial lens requires OPD mode 1")
    l, m, n = rays[..., 3], rays[..., 4], rays[..., 5]
    path = lens_phase(item, n1, n2, x, y, l, m, n, 0., 0., 0., 0., 1.)
    ny, nx = x.shape
    iy, ix = ny//2, nx//2
    # 实测相邻奇偶采样点的光程差还包含首个区间的梯形积分误差，量级为 Δx⁴/(8f³)。
    for coord, cosine, pilot, sample, local, parity in (
        (x, l, before[0], (iy, ix+1), path[iy, ix+1], np.arange(nx) % 2),
        (y, m, before[1], (iy+1, ix), path[iy+1, ix], (np.arange(ny) % 2)[:, None]),
    ):
        h = coord[sample]
        slope = h * (1/complex(pilot.position, pilot.rayleigh)).real
        gradient = n2*cosine[sample] - n1*slope/np.hypot(1., slope)
        path += (parity-.5) * (.5*h*gradient - local)
    return path
