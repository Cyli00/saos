"""在接收光纤的像面网格上，归一化 Huygens 复场与高斯模式的重叠积分。"""

import math

import numpy as np
from numba import njit, prange

from ..kernel import PARALLEL_LOCK
from ..operands import Operands
from ..trace import launched, trace
from .fiber import FiberCoupling
from .fiber_fast import finite_source_amplitude, finite_source_efficiency, incident_path, transmission_amplitude
from .fiber_plate import require_plate_hits
from .sampling import field_xy


@njit(cache=True, parallel=True)
def _spherical_field(coordinate, wavelength, wavelets, axial, amplitudes, radius):
    n = len(coordinate)
    field = np.zeros((n, n), np.complex128)
    for iy in prange(n):
        y = coordinate[iy]
        for ix in range(n):
            x = coordinate[ix]
            total = 0j
            for k in range(len(amplitudes)):
                dx2 = x*x + y*y - 2*(x * wavelets[k, 0] + y * wavelets[k, 1])
                distance = math.sqrt(radius*radius + dx2)
                phase = -2*math.pi / wavelength * dx2 / (radius + distance)
                inclination = (axial[k] - wavelets[k, 2] / distance) * .5
                total += amplitudes[k] * inclination * complex(math.cos(phase), math.sin(phase))
            field[iy, ix] = total
    return field


def evaluate(system, settings):
    """对当前场点和波长积分。像面每轴至少取 32 点，随入瞳采样增至 128 点。"""
    hx, hy = field_xy(system, settings.field)
    if system.items[-1].surface.curvature:
        raise NotImplementedError("Huygens fiber coupling at a curved image surface")
    radius = settings.sampling // 2 - 1
    axis = np.arange(-radius, radius + 1) / radius
    px, py = np.meshgrid(axis, axis)
    disk = np.hypot(px, py) <= 1. - .5/radius
    px, py = px[disk], py[disk]
    chief_index = len(px) // 2
    start = launched(system, *system.vignetted_pupil(px, py, hx, hy), hx, hy, None)
    block = trace(system, px, py, hx, hy, start=start)
    require_plate_hits(system, block)
    valid = (block.error == 0) & (block.vig == 0)
    if system.finite_object and not settings.ignore_source:
        efficiency = finite_source_efficiency(system, settings)
        source = finite_source_amplitude(start[3], chief_index, settings)
    else:
        source = np.sqrt(system.pupil_weight(px, py))
        launched_power = np.sum(source**2)
    if settings.polarization:
        source[valid] *= transmission_amplitude(system, block, start)[valid]
    if not system.finite_object or settings.ignore_source:
        efficiency = float(np.sum(source[valid]**2) / launched_power)
    if not np.any(valid) or efficiency <= 0:
        return FiberCoupling(efficiency, 0., 0., 0j)
    chief = block.part(slice(chief_index, chief_index + 1))
    if chief.error[0]:
        raise ValueError("chief ray did not reach the fiber plane")
    center = np.array([chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]])
    dz = settings.receiver_decenter[2]
    chief_direction = np.array([chief.l[0, -1], chief.m[0, -1], chief.n[0, -1]])
    chief_center = center + dz * chief_direction / chief_direction[2]
    position = np.column_stack((block.x[valid, -1], block.y[valid, -1], block.z[valid, -1]))
    cosines = np.column_stack((block.l[valid, -1], block.m[valid, -1], block.n[valid, -1]))
    intersections = position + dz * cosines / cosines[:, 2, None]
    center = np.average(intersections, weights=source[valid]**2, axis=0)
    lam = system.wavelength * .001
    index = abs(system.n_before(len(system.items)-1))
    na = np.asarray(settings.receiver_na)
    waist = lam * np.sqrt(1 - (na/index)**2) / (np.pi * na)
    pixels = max(32, settings.sampling // 2)
    pitch = .8 * min(waist) * min(1., np.sqrt(64 / pixels))
    coordinate = pitch * (np.arange(pixels) - pixels // 2)
    offset = np.asarray(settings.receiver_decenter[:2]) - center[:2]
    if settings.align_receiver:
        offset += chief_center[:2]
    mode = np.exp(-(((coordinate[None, :] - offset[0])/waist[0])**2
                    + ((coordinate[:, None] - offset[1])/waist[1])**2))
    if not np.any(mode**2):
        return FiberCoupling(efficiency, 0., 0., 0j)
    spans = [np.max(abs(axis[valid])) for axis in (px, py)]
    if all(span < np.max(abs(axis)) for span, axis in zip(spans, (px, py))):
        raise NotImplementedError("Huygens fiber diffraction cell for pupil clipping across both axes")
    if system.has_pose:
        raise NotImplementedError("Huygens fiber diffraction cell for tilted or decentred systems")
    optics = Operands(system.primary_system())
    distance = abs(optics.expp() - dz)
    if not distance or not np.isfinite(distance):
        raise NotImplementedError("Huygens fiber sampling requires a finite exit pupil")
    edge = abs(coordinate[0])
    reference = system.lens.raw.get("HYPR", "HYPR 0").split()[1]
    spherical = reference == "2" or (reference == "0" and edge**2 / (np.hypot(distance, edge) + distance) > lam/4)
    t = coordinate / lam
    frequency = t * optics.expd() / (1.22 * distance * radius)
    envelope = np.where(abs(frequency) <= 1., np.sinc(frequency), 0.)
    entrance = incident_path(system, block, start, chief_index)
    path = block.opl[valid, -1] + block.phase[valid, -1] + entrance[valid]
    path -= chief.opl[0, -1] + chief.phase[0, -1] + entrance[chief_index]
    path -= system.items[-1].n_after * dz / chief_direction[2]
    direction = system.items[-1].n_after * cosines
    path += np.sum((center - position) * direction, axis=1)
    weight = source[valid] * np.exp(-2j * np.pi * path / lam)
    if spherical:
        if system.items[-1].sign < 0 or optics.expp() >= dz or hx or hy:
            raise NotImplementedError("off-axis, reflective or virtual-pupil spherical Huygens fiber reference")
        relative = position - center
        along = np.sum(relative * cosines, axis=1)
        perpendicular2 = np.sum(relative**2, axis=1) - along**2
        if np.any(perpendicular2 >= distance**2):
            raise NotImplementedError("Huygens rays miss the exit-pupil reference sphere")
        vertex = np.sqrt(distance**2 - perpendicular2)
        wavelets = relative - (vertex + along)[:, None] * cosines
        weight *= np.exp(-2j * np.pi / lam * perpendicular2 / (distance + vertex))
        with PARALLEL_LOCK:
            field = _spherical_field(coordinate, lam, wavelets, cosines[:, 2], weight, distance)
    else:
        field = np.zeros((pixels, pixels), dtype=complex)
        for i in range(0, len(weight), 2048):
            group = slice(i, i + 2048)
            x = np.exp(-2j*np.pi*np.outer(direction[group, 0], t))
            y = np.exp(-2j*np.pi*np.outer(t, direction[group, 1]))
            field += (y * weight[group]) @ x
    field *= np.outer(envelope, envelope)
    if any(settings.receiver_tilt):
        tx, ty = np.tan(np.deg2rad(settings.receiver_tilt))
        field *= np.exp(2j*np.pi*index*(ty*t[None, :] - tx*t[:, None]))
    overlap = np.sum(field * mode) / np.sqrt(np.sum(abs(field)**2) * np.sum(mode**2))
    amplitude = complex(overlap * np.sqrt(efficiency))
    return FiberCoupling(efficiency, float(abs(overlap)**2), abs(amplitude)**2, amplitude)
