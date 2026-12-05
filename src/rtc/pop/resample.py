"""按处方面的 POPS 参数，在新像元上分别重建辐照度与复振幅相位。"""

import math
from dataclasses import replace

import numpy as np


def _interpolate(values, coordinate, start, pitch, axis):
    t = (coordinate-start)/pitch
    i = np.floor(t).astype(np.int64)
    n = values.shape[axis]
    j = np.clip(i, 0, n-2)
    weight = .5 - .5*np.cos(np.pi*(t-i))
    valid = (i >= 0) & (i < n-1)
    if axis == 0:
        weight = weight[:, None]
        valid = valid[:, None]
    return np.where(valid, (1.-weight)*np.take(values, j, axis=axis)
                    + weight*np.take(values, j+1, axis=axis), 0.)


def resample(beam, sampling, width):
    """把复场投影至新矩形网格，保持离散积分功率，维持每轴的导引束参考。"""
    f = beam.field
    nx, ny = sampling
    if any(n < 32 or n > 16384 or n & (n-1) for n in sampling):
        raise ValueError("invalid POP resample dimensions")
    if any(not math.isfinite(length) or length <= 0 for length in width):
        raise ValueError("invalid POP resample width")
    dx, dy = width[0]/nx, width[1]/ny
    x, y = (np.arange(nx)-nx//2)*dx, (np.arange(ny)-ny//2)*dy

    def sample(data):
        return _interpolate(_interpolate(data, x, f.x_min, f.dx, 1), y, f.y_min, f.dy, 0)

    components = [f.ex] if f.ey is None else [f.ex, f.ey]
    output = [np.sqrt(sample(abs(a)**2))*np.exp(1j*np.angle(sample(a))) for a in components]
    source_power = sum(np.vdot(a, a).real for a in components)*f.dx*f.dy
    power = sum(np.vdot(a, a).real for a in output)*dx*dy
    if not power and source_power:
        raise ValueError("resampled POP grid misses the beam")
    scale = math.sqrt(source_power/power) if power else 1.
    return replace(beam, field=replace(f, ex=output[0]*scale, ey=output[1]*scale if f.ey is not None else None,
                                       dx=dx, dy=dy, x_min=x[0], y_min=y[0]))


def surface_sampling(beam, surface):
    record = surface.raw.get("POPS")
    if not record:
        return beam
    v = tuple(float(value) for value in record.split()[1:])
    if len(v) != 16 or any(not math.isfinite(value) for value in v):
        raise ValueError("invalid native POPS surface record")
    if any(v[1:7]) or any(v[13:]):
        raise NotImplementedError("unsupported POP surface propagation override")
    if v[0] or v[12]:
        from .refit import refit
        beam = refit(beam)
    if not v[7]:
        return beam
    if v[12]:
        ny, nx = beam.field.ex.shape
        sampling = (nx, ny)
        width = tuple(p.size*math.sqrt(math.pi*n) for p, n in zip((beam.pilot_x, beam.pilot_y), sampling))
    else:
        if not all(s.is_integer() and 1 <= s <= 10 for s in v[8:10]):
            raise ValueError("invalid native POP resampling codes")
        sampling = tuple(16 << int(s) for s in v[8:10])
        width = v[10:12]
    return resample(beam, sampling, width)
