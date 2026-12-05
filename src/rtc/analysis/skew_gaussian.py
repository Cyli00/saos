"""偏斜高斯束。沿视场主光线在两个随动截面传递基模，面上足迹和垂轴束腰分别给出。"""

from __future__ import annotations

import math
import operator
from copy import copy
from dataclasses import dataclass
from functools import partial
from pathlib import Path

import numpy as np

from .. import kernel
from ..registry import register
from ..trace import launched, trace
from .gaussian import GaussianBeam
from .gaussian_nsc import _native_system
from .skew_plate import exit_pencil, optical_distance
from .sampling import field_xy, require_homogeneous_media


@dataclass(frozen=True)
class SkewBeam:
    """逐面 x、y 光束参数及其在本面局部坐标系内的垂轴单位方向。"""

    surface: int
    x: GaussianBeam
    y: GaussianBeam
    x_direction: tuple[float, float, float]
    y_direction: tuple[float, float, float]


def _unit(v):
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    if np.any(length == 0.) or not np.isfinite(length).all():
        raise ValueError("skew Gaussian beam has an undefined transverse direction")
    return v / length


def _pencil(local, point, direction, axes, curvature, beam, plate):
    delta = (.001 * beam)[:, None] * axes
    offsets = np.concatenate((delta, -delta))
    slopes = offsets * np.tile(curvature, 2)[:, None]
    if plate:
        points, directions = exit_pencil(plate, point, direction, offsets, slopes)
    else:
        rays, error, _, _ = kernel.trace(local, *(point + offsets).T, _unit(direction + slopes))
        if np.any(error):
            raise ValueError("skew Gaussian defining ray missed the surface")
        points, directions = rays[:, 0, :3], rays[:, 0, 3:6] * local.sign[0]
    half = .002 * beam[:, None]
    footprint = (points[:2] - points[2:]) / half
    slopes = (directions[:2] - directions[2:]) / half
    outgoing = _unit(directions[:2] + directions[2:])
    transverse = footprint - np.sum(footprint * outgoing, axis=1)[:, None] * outgoing
    scale = np.linalg.norm(transverse, axis=1)
    return _unit(transverse), np.ones(2) if plate else scale, np.sum(slopes * transverse, axis=1) / scale**2


def skew_gaussian(system, waist_x=.05, waist_y=.05, waist_distance=0., *, field=1, start=1, end=None, wave=0):
    """用当前波长计算起始面至结束面的偏斜基模。腰半径及起始面向右到腰的距离用 mm，发散半角用弧度。"""
    plates = {}
    if isinstance(system, (Path, str)):
        system, plates = _native_system(system, wave, "SkewGaussianBeam")
        for number in plates:
            if (number != len(system.items) - 1 or system.has_pose or system.items[number-1].thickness
                    or system.items[number].surface.curvature or system.items[number].n_after != 1):
                raise NotImplementedError("skew Gaussian NSC exit requires a coaxial plate terminating at a flat image")
    elif wave:
        raise ValueError("wave selects a wavelength only for a native lens file")
    end = len(system.items) if end is None else operator.index(end)
    start = operator.index(start)
    waists = np.array([waist_x, waist_y], dtype=float)
    if not 1 <= start <= end <= len(system.items) or not np.isfinite([*waists, waist_distance]).all() or min(waists) <= 0:
        raise ValueError("require positive finite waists, a finite waist distance and an ordered surface range")
    if system.lens.units != "MM" or any(it.type == "NONSEQCO" for it in system.items):
        raise NotImplementedError("skew Gaussian propagation requires sequential millimetre geometry")
    require_homogeneous_media(system.items, "skew Gaussian beam propagation")
    if (system.finite_object and system.lens.aperture_type == "EPD" and system.lens.field_type in ("OP1", "ANGLE")
            and system.lens.ray_aiming == 0 and not system.allow_unverified):
        system = copy(system)
        system.allow_unverified = True
    hx, hy = field_xy(system, field)
    pupil = np.zeros(1)
    initial = launched(system, *system.vignetted_pupil(pupil, pupil, hx, hy), hx, hy, None)
    ray = trace(system, pupil, pupil, hx, hy, start=initial)
    if ray.error[0] and abs(ray.error[0]) <= end:
        raise ValueError("skew Gaussian chief ray did not reach the requested surface")
    direction = np.asarray(initial[3]).reshape(-1, 3)[0]
    axes = None
    previous = None
    wavelength = system.wavelength * .001
    q = -waist_distance + 1j * np.pi * waists**2 * abs(system.n_before(start-1)) / wavelength
    rows = []
    for k, it in enumerate(system.items[:end]):
        rot = it.launch_pose()[:3, :3]
        point = np.array([ray.x[0, k], ray.y[0, k], ray.z[0, k]])
        position = rot @ point + it.launch_pose()[:3, 3]
        sign_in = np.sign(system.n_before(k))
        if k >= start and previous is not None:
            q += sign_in * (optical_distance(plates[k], direction) if k in plates else (position - previous) @ direction)
        if k + 1 < start:
            direction = rot @ np.array([ray.l[0, k], ray.m[0, k], ray.n[0, k]]) * it.sign
            previous = position
            continue
        if axes is None:
            frame = system.items[k-1].launch_pose()[:3, :3] if it.type == "COORDBRK" and k else rot
            local_d = frame.T @ direction
            axes = _unit(np.stack((np.cross([0., 1., 0.], local_d), np.cross(local_d, [1., 0., 0.])))) @ frame.T
        before = 1 / q
        curvature = np.where(before.real == 0, 1e-10, before.real)
        beam = np.sqrt(-wavelength / (np.pi * abs(system.n_before(k)) * before.imag))
        local_axes, scale, power = _pencil(system.packed().local_surface(k), point, rot.T @ direction,
                                           axes @ rot, sign_in * curvature, beam, plates.get(k))
        width = scale * beam
        inverse = it.sign * power - 1j * wavelength / (np.pi * abs(it.n_after) * width**2)
        if it.reflect and it.type == "STANDARD" and it.surface.curvature == 0:
            # 同顶点平面镜严格反转实部；用约 1e-7 弧度的试探光线角差相减会损失有效位。
            inverse = -np.conj(before)
            width = beam
        _, dx, dy = it.shape.sag(*point[:2])
        outgoing = np.array([ray.l[0, k], ray.m[0, k], ray.n[0, k]])
        angles = np.arctan2(outgoing[:2], outgoing[2]) + np.arctan([dx, dy])
        footprint = width if it.type == "COORDBRK" else width / abs(np.cos(angles))
        flat = (before.real == 0) & (abs(inverse.real - 1e-10) < 1e-20)
        inverse[flat] = 1j * inverse[flat].imag
        q = 1 / inverse
        waist = np.sqrt(q.imag * wavelength / (np.pi * abs(it.n_after)))
        outputs = [GaussianBeam(it.index, footprint[j], waist[j], q[j].real,
                                1/inverse[j].real if inverse[j].real else math.inf,
                                math.atan(wavelength / (np.pi * abs(it.n_after)*waist[j])), q[j].imag) for j in range(2)]
        rows.append(SkewBeam(it.index, *outputs, *map(tuple, local_axes)))
        axes = local_axes @ rot.T
        direction = rot @ np.array([ray.l[0, k], ray.m[0, k], ray.n[0, k]]) * it.sign
        previous = position
    return tuple(rows)


def _operand(request, attribute):
    wave, field, distance, waist = request.data[:4]
    if not all(map(math.isfinite, (wave, field, distance, waist))):
        raise ValueError("non-finite skew Gaussian settings")
    lens = request.lens
    system = request.system(int(wave) if 1 <= wave <= len(lens.active_wavelengths) else 0)
    image = len(system.items)
    start = request.int1 if 1 <= request.int1 <= image else 1
    end = request.int2 if 1 <= request.int2 <= image else image
    if start > end:
        start, end = 1, image
    field = int(field) if 1 <= field <= len(lens.fields) else 1
    width = abs(waist) or 1.
    result = skew_gaussian(system, width, width, distance, start=start, end=end, field=field)[-1]
    value = getattr(result.x if waist < 0 else result.y, attribute)
    return 1e10 if math.isinf(value) else value


for _name, _attribute in {"GBSS": "size", "GBSW": "waist", "GBSP": "position", "GBSR": "radius",
                           "GBSD": "divergence"}.items():
    register(_name, summary=f"Skew Gaussian beam {_attribute}", reconciled=True)(partial(_operand, attribute=_attribute))
