"""用采样束宽与半峰值区域的相位曲率，重新计算导引束及其相位参考。"""

import math
from dataclasses import replace

import numpy as np

from .beam import Pilot


def refit(beam):
    """在原坐标上拟合两个高斯导引束，保留变换参考后复场的绝对相位。"""
    f = beam.field
    ny, nx = f.ex.shape
    x, y = np.meshgrid(f.x_min+np.arange(nx)*f.dx, f.y_min+np.arange(ny)*f.dy)
    intensity = abs(f.ex)**2
    phase_field = f.ex
    if f.ey is not None:
        intensity = intensity+abs(f.ey)**2
        if np.sum(abs(f.ey)**2) > np.sum(abs(f.ex)**2):
            phase_field = f.ey
    total = intensity.sum()
    if not total:
        raise ValueError("cannot fit a pilot to a field with zero power")
    mask = intensity >= .5*intensity.max()
    xs, ys = x[mask], y[mask]
    basis = np.column_stack((xs**2, ys**2, xs*ys, xs, ys, np.ones_like(xs)))
    coefficients, _, rank, _ = np.linalg.lstsq(basis, np.angle(phase_field[mask]), rcond=None)
    if rank < 6:
        raise NotImplementedError("insufficient independent samples for fitting the POP pilot phase")
    delta = 0.
    pilots = []
    for coord, old, coefficient in zip((x, y), (beam.pilot_x, beam.pilot_y), coefficients[:2], strict=True):
        center = np.sum(intensity*coord)/total
        size2 = 4*np.sum(intensity*(coord-center)**2)/total
        curvature = 1/old.reference_radius-f.wavelength_mm*coefficient/np.pi
        q = 1/complex(curvature, -f.wavelength_mm/(np.pi*size2))
        new = Pilot(q.real, q.imag, math.sqrt(f.wavelength_mm*q.imag/np.pi))
        delta = delta + .5*(math.atan2(new.position, new.rayleigh)-math.atan2(old.position, old.rayleigh))
        # 真机用介质波长拟合曲率，随后按真空波长转换复场的相位参考。
        delta += np.pi*coord**2/(f.wavelength_mm*beam.index)*(1/new.reference_radius-1/old.reference_radius)
        pilots.append(new)
    scale = np.exp(1j*delta)
    field = replace(f, ex=f.ex*scale, ey=None if f.ey is None else f.ey*scale,
                    reference_radii=tuple(p.reference_radius for p in pilots))
    return replace(beam, field=field, pilot_x=pilots[0], pilot_y=pilots[1])
