"""通光孔径内的矢高、斜率、曲率和相位统计，参数顺序依照 OpticStudio 的 MFE。"""

from __future__ import annotations

from functools import partial

import numpy as np
from numba import njit

from . import geometry, kernel, surface_series
from .registry import register
from .zmx import Surface


def _choice(value, choices, label):
    if value not in choices:
        raise ValueError(f"{label} must be one of {list(choices)}, got {value}")
    return int(value)


def _direction(x, y, r, orientation):
    if orientation == 2:
        return 1.0, 0.0
    if orientation == 3:
        return 0.0, 1.0
    ux = np.divide(x, r, out=np.ones_like(x), where=r != 0)
    uy = np.divide(y, r, out=np.zeros_like(y), where=r != 0)
    return (-uy, ux) if orientation == 1 else (ux, uy)


@njit(cache=True)
def _phase_map(row, x, y):
    phase = np.empty(x.size)
    dx, dy = np.empty(x.size), np.empty(y.size)
    for i in range(x.size):
        phase[i], dx[i], dy[i] = surface_series.gradient(row, x[i], y[i])
    return phase, dx, dy


def _samples(radius, sample):
    count = 2**(sample + 4) + 1
    axis = np.linspace(-radius, radius, count)
    height = max(1, 65536 // count)
    for first in range(0, count, height):
        x, y = np.meshgrid(axis, axis[first:first + height])
        inside = x*x + y*y <= radius*radius
        yield x[inside], y[inside]


def _statistic(values_at, radius, sample, data):
    low, high = np.inf, -np.inf
    positions = [0.0] * 4
    sum_squares, count = 0.0, 0
    for x, y in _samples(radius, sample):
        values = values_at(x, y)
        if not np.all(np.isfinite(values)):
            raise NotImplementedError("surface is undefined inside the sampled aperture")
        if data == 1:
            sum_squares += float(np.sum(values * values))
            count += values.size
            continue
        i, j = np.argmin(values), np.argmax(values)
        if values[i] < low:
            low = values[i]
            positions[:2] = [x[i], y[i]]
        if values[j] > high:
            high = values[j]
            positions[2:] = [x[j], y[j]]
    if data == 1:
        return np.sqrt(sum_squares / count)
    return (high - low, low, high, *positions)[data - 2]


def _surface_data(request, name):
    data, sample, mode, remove, bfs, orientation = request.data
    phase = name in ("DPHS", "QSLP")
    data = _choice(data or 1, range(1, 13 if phase else 17), "Data")
    sample = _choice(sample or 1, range(1, 11), "Sampling")
    orientation = _choice(orientation, range(4), "Orientation")
    _choice(bfs, range(3), "BFS")
    _choice(remove, range(4 if phase else 5), "Remove")
    _choice(mode, (0, 1), "Mode" if phase else "Off-Axis")
    if mode:
        raise NotImplementedError(f"{name} supports centered surface data in mode 0")
    try:
        surface = request.lens.surface(request.int1)
    except KeyError as error:
        raise ValueError(f"surface {request.int1} does not exist") from error
    radius = surface.semi_diameter
    if radius <= 0 or not np.isfinite(radius):
        raise ValueError("surface requires a finite positive clear semi-diameter")
    if surface.aperture_code not in (0, 1, 10) or surface.ap_dx or surface.ap_dy or surface.ap_min or (
        surface.aperture_code == 1 and surface.ap_max != radius
    ):
        raise NotImplementedError("surface data requires a centered circular clear aperture")
    shape = geometry.make(surface)
    row = shape.row()
    if phase:
        if shape.kind != "BINARY_2":
            raise NotImplementedError("phase statistics require a supported phase surface (Binary 2)")
        if row[kernel.ORDER] != 1:
            raise NotImplementedError("phase statistics for diffraction orders other than +1 are unverified")
        power = 0.0
        if remove == 3 and shape.count():
            power = row[surface_series.COEFF] * (radius / shape.radius())**2 / (2 * np.pi)
            row[surface_series.COEFF] = 0.0
        if data >= 9:
            return power if data == 12 else 0.0

        def values_at(x, y):
            value, dx, dy = _phase_map(row, x, y)
            if name == "DPHS":
                return value / (2 * np.pi)
            ux, uy = _direction(x, y, np.hypot(x, y), orientation)
            return (dx*ux + dy*uy) / (2 * np.pi)

    else:
        if surface.type not in ("STANDARD", "EVENASPH", "BICONICX"):
            raise NotImplementedError(f"{name} sampling is unverified for {surface.type}")
        sphere = surface.type == "STANDARD" and not surface.conic
        if data >= 11:
            return 0.0
        if remove == 2 and not sphere:
            raise NotImplementedError(f"{name} best-fit sphere for an aspheric surface is unverified")
        if remove in (3, 4):
            raise NotImplementedError(f"{name} composite/STAR sag removal is unverified")
        if data >= 9:
            return 1/surface.curvature if data == 9 and remove and surface.curvature else 0.0
        if sphere and remove:
            return -radius if data in (6, 8) else 0.0
        if name == "DCRV":
            if not sphere or data not in (1, 3, 4):
                raise NotImplementedError("DCRV supports spherical RMS, minimum and maximum curvature")
            return abs(surface.curvature) if data == 1 else surface.curvature
        base = geometry.Standard(Surface(surface.index, curvature=surface.curvature)).row() if remove else None

        def sag(x, y):
            value = kernel.sag(row, x, y)[0]
            return value if base is None else value - kernel.sag(base, x, y)[0]

        def values_at(x, y):
            if name == "DSAG":
                return sag(x, y)
            r = np.hypot(x, y)
            ux, uy = _direction(x, y, r, orientation)
            # 实测切向与弧矢差分步长随局部半径变化，直角坐标方向则用通光半径。
            h = (np.where(r == 0, radius, r) if orientation < 2 else radius) * 0.001
            return (sag(x + h*ux, y + h*uy) - sag(x - h*ux, y - h*uy)) / (2*h)

    if name in ("QSLP", "DSLP") and orientation == 1 and surface.type != "BICONICX" and data in range(5, 9):
        raise NotImplementedError("extremum coordinates of a rotationally symmetric sagittal slope depend on roundoff")
    return _statistic(values_at, radius, sample, data)


for _name, _summary in {
    "DSAG": "通光孔径内的面形矢高统计",
    "DSLP": "通光孔径内的方向斜率统计",
    "DCRV": "球面曲率的 RMS 与极值",
    "DPHS": "二元二型面的相位统计（波）",
    "QSLP": "二元二型面的方向相位斜率统计（波/镜头单位）",
}.items():
    register(_name, summary=_summary, reconciled=_name != "DCRV")(partial(_surface_data, name=_name))


def _gradient_index(request, point):
    from .grin import KINDS, analytic_gradient

    items = request.system(request.int2).items
    if not 1 <= request.int1 < len(items):
        raise ValueError("gradient index sampling requires a surface with an exit")
    front, back = items[request.int1-1:request.int1+1]
    if front.type not in KINDS:
        raise NotImplementedError(f"gradient index samples for {front.type}")
    radius = max(front.semi, back.semi)
    x, y = ((0., 0.), (0., radius), (radius, 0.))[point % 3]
    face = front if point < 3 else back
    z = float(face.shape.sag(x, y)[0]) + (0. if point < 3 else front.thickness)
    value = analytic_gradient(front.shape.profile, x, y, z)[0]
    if not np.isfinite(value):
        raise ValueError("gradient index is undefined at the requested point")
    return value


for _point, _where in enumerate(("front vertex", "front +y", "front +x", "rear vertex", "rear +y", "rear +x")):
    register(f"I{_point+1}VA", summary=f"Gradient index at the {_where}. Surf, Wave.", reconciled=True)(
        partial(_gradient_index, point=_point))
