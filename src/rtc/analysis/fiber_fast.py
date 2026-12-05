"""快速单模耦合。以入瞳网格采样，在接收光纤的方向斜率空间积分复振幅。"""

from copy import copy
from dataclasses import replace

import numpy as np

from ..polarization import propagate
from ..trace import launched, trace
from .diffraction import pupil_amplitude
from .fiber import FiberCoupling
from .fiber_plate import require_plate_hits
from .sampling import field_xy


def _pupil(samples):
    radius = samples // 2
    axis = np.arange(-radius, radius + 1)
    x, y = np.meshgrid(axis, axis)
    if samples <= 128:
        sub = np.arange(-2, 3) * .1
        area = sum((x + dx)**2 + (y + dy)**2 <= radius**2 for dx in sub for dy in sub) / 25
        mask = area > 0
    else:
        area = x*x + y*y < radius**2
        mask = x*x + y*y <= radius**2
    return x[mask] / radius, y[mask] / radius, area[mask] / radius**2, mask


def _angular_area(slopes, mask, samples):
    grid = np.full((*mask.shape, 2), np.nan)
    grid[mask] = slopes
    grid = np.pad(grid, ((1, 1), (1, 1), (0, 0)), constant_values=np.nan)
    center = grid[1:-1, 1:-1]
    area = np.ones(mask.shape)
    for before, after in ((grid[1:-1, :-2], grid[1:-1, 2:]), (grid[:-2, 1:-1], grid[2:, 1:-1])):
        first, last = np.isfinite(before[..., 0]), np.isfinite(after[..., 0])
        span = np.where(last[..., None], after, center) - np.where(first[..., None], before, center)
        area *= np.linalg.norm(span, axis=-1) * (samples / 2) / np.where(first & last, 2., 1.)
    return area[mask]


def finite_source_amplitude(direction, chief_index, settings):
    """源光纤各截面的角谱振幅；主光线对齐与附加角在这两个截面中独立定义。"""
    na = np.asarray(settings.source_na)
    tangent = na / np.sqrt(1 - na**2)
    slopes = direction[:, :2] / direction[:, 2, None]
    angles = np.deg2rad(settings.source_angles)
    if settings.align_source:
        angles = angles + np.arctan(slopes[chief_index])
    if np.any(angles):
        slopes = np.tan(np.arctan(slopes) - angles)
    return np.exp(-np.sum((slopes / tangent)**2, axis=1))


def transmission_amplitude(system, rays, start):
    """已发射光线通过界面的振幅透过率；入瞳切趾由入射场计入。"""
    optical = system
    if system.lens.pupil_apodization[1]:
        optical = copy(system)
        optical.lens = replace(system.lens, raw={**system.lens.raw, "GFAC": "GFAC 0 0"})
    result = propagate(optical, rays, start)
    return np.sqrt(result.intensity(unpolarized=system.lens.polarization.unpolarized))


def incident_path(system, rays, start, chief):
    """由发射点和首面交点求入射光程。无穷远物的相位参考为垂直于主光线的平面。"""
    local = np.column_stack((rays.x[:, 0], rays.y[:, 0], rays.z[:, 0]))
    pose = system.items[0].launch_pose()
    points = local @ pose[:3, :3].T + pose[:3, 3]
    if system.finite_object:
        origin = np.column_stack(start[:3])
        origin[:, 2] += system.items[0].vertex_z
        distance = np.linalg.norm(points - origin, axis=1)
    else:
        distance = points @ start[3][chief]
    return abs(system.n_before(0)) * distance


def _source(system, settings):
    hx, hy = field_xy(system, settings.field)
    use_fiber = system.finite_object and not settings.ignore_source
    if use_fiber and (system.lens.ray_aiming or np.any(system.vignetting_factors(hx, hy))):
        raise NotImplementedError("finite fiber source normalization with ray aiming or pupil vignetting factors")
    x, y, weights, mask = _pupil(settings.sampling)
    start = launched(system, *system.vignetted_pupil(x, y, hx, hy), hx, hy, None)
    rays = trace(system, x, y, hx, hy, start=start)
    require_plate_hits(system, rays)
    if not use_fiber:
        amplitude = pupil_amplitude(system, x, y)
        source_power = np.sum(weights * amplitude**2)
    else:
        na = np.asarray(settings.source_na)
        tangent = na / np.sqrt(1 - na**2)
        amplitude = finite_source_amplitude(start[3], np.argmin(x*x + y*y), settings)
        distance = system.entrance_pupil()[0] + system.object_thickness
        source_power = np.pi / 2 * np.prod(tangent) * (distance / system.pupil_radius())**2
    if settings.polarization:
        amplitude *= transmission_amplitude(system, rays, start)
    valid = (rays.error == 0) & (rays.vig == 0)
    efficiency = min(1., np.sum((weights * amplitude**2)[valid]) / source_power)
    return rays, start, amplitude, weights, mask, valid, float(efficiency)


def finite_source_efficiency(system, settings):
    """有限源的系统效率，用整个角谱归一化进入入瞳并透过系统的功率。"""
    return _source(system, settings)[-1]


def evaluate(system, settings):
    """在接收光纤的斜率网格中计算单色光瞳复场与高斯模式的归一化积分。"""
    rays, start, source, weights, mask, valid, efficiency = _source(system, settings)
    position = np.column_stack((rays.x[:, -1], rays.y[:, -1], rays.z[:, -1]))
    direction = np.column_stack((rays.l[:, -1], rays.m[:, -1], rays.n[:, -1]))
    pupil_indices = np.flatnonzero(mask)
    chief = np.searchsorted(pupil_indices, mask.size // 2)
    center = np.asarray(settings.receiver_decenter)
    if settings.align_receiver:
        center = center + position[chief]
    index = system.items[-1].n_after
    lam = system.wavelength * .001
    na = np.asarray(settings.receiver_na)
    tangent = na / np.sqrt(abs(index)**2 - na**2)
    with np.errstate(invalid="ignore", divide="ignore"):
        image_slopes = direction[:, :2] / direction[:, 2, None]
    slopes = image_slopes
    if any(settings.receiver_tilt):
        ax, ay = np.deg2rad(settings.receiver_tilt)
        sx, sy, cx, cy = np.sin(ax), np.sin(ay), np.cos(ax), np.cos(ay)
        rotated = direction @ np.array([[cy, 0., sy], [sx*sy, cx, -sx*cy], [-cx*sy, sx, cx*cy]])
        slopes = rotated[:, :2] / rotated[:, 2, None]
    area = _angular_area(slopes, mask, settings.sampling)
    valid &= np.isfinite(area) & (area > 0)
    if not np.any(valid):
        return FiberCoupling(efficiency, 0., 0., 0j)
    offset = position - center
    tail = (offset[:, :2] - offset[:, 2, None] * image_slopes) * na / (40 * lam)
    exponent = np.sum((slopes / tangent)**2 + tail**2, axis=1)
    receiver = np.where(exponent <= 30., np.exp(-exponent), 0.)
    path = incident_path(system, rays, start, chief) + rays.opl[:, -1] + rays.phase[:, -1]
    delta = path - path[chief] - index * np.sum(offset * direction, axis=1)
    phase = np.exp(-2j * np.pi * delta[valid] / lam)
    angular = (weights * area)[valid]
    energy = np.sum(angular * source[valid]**2)
    if energy <= 0:
        return FiberCoupling(efficiency, 0., 0., 0j)
    overlap = np.sum(angular * source[valid] * receiver[valid] * phase)
    amplitude = overlap * np.sqrt(efficiency * 2 / (np.pi * np.prod(tangent) * energy))
    power = float(abs(amplitude)**2)
    if power > efficiency:
        return FiberCoupling(efficiency, 0., 0., 0j)
    return FiberCoupling(efficiency, power / efficiency, power, complex(amplitude))
