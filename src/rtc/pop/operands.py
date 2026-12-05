"""OpticStudio POPD 的整面统计、POPI 的单像元值，及 POP 光纤重叠。"""

import math
import operator
from dataclasses import replace
from pathlib import Path

import numpy as np

from ..analysis.pop_fiber import PopFiberCoupling, gaussian_receiver, pop_fiber_overlap
from ..analysis.sampling import field_xy
from ..registry import register
from ..trace import trace
from .propagators import propagate_axis
from .unpolarized import IncoherentPlane


def pop_pixel(plane, code, pixel):
    """按从零起算的行优先像素号读取 POPI。强度单位 W/mm²，复振幅分量单位 √W。"""
    field = plane.field
    pixel, code = operator.index(pixel), operator.index(code)
    if pixel < 0 or pixel >= field.ex.size or not 0 <= code <= 8:
        return 0.
    ex = field.ex.flat[pixel]
    ey = 0j if field.ey is None else field.ey.flat[pixel]
    if code <= 2:
        return (abs(ex)**2 + abs(ey)**2, abs(ex)**2, abs(ey)**2)[code]
    if code <= 6:
        return (ex.real, ex.imag, ey.real, ey.imag)[code-3] * math.sqrt(field.dx * field.dy)
    return np.angle((ex, ey)[code-7])


def _intensity(components):
    return sum(abs(e)**2 for e in components)


def _m_squared(plane, axis, components):
    field = plane.field
    pitch, pilot = ((field.dy, plane.pilot_y), (field.dx, plane.pilot_x))[axis]
    count = field.ex.shape[axis]
    waist, far = [], []
    for component in components:
        values, delta = propagate_axis(component, axis, pitch, field.wavelength_mm, pilot, -pilot.position)
        x = (np.arange(count)-count//2)*delta
        if axis == 0:
            x = x[:, None]
        # 真机的远场评估距离是十万个导引瑞利长度，仍包含有限距离的二次相位。
        phase = np.exp(-1j*math.pi*x*x/(field.wavelength_mm*pilot.rayleigh*1e5))
        waist.append(values)
        far.append(np.fft.fftshift(np.fft.fft(values*phase, axis=axis), axes=axis))
    weight = _intensity(waist)
    wx = np.sum(weight*(x-np.sum(weight*x)/weight.sum())**2)/weight.sum()
    k = np.fft.fftshift(np.fft.fftfreq(count, delta))
    if axis == 0:
        k = k[:, None]
    weight = _intensity(far)
    wk = np.sum(weight*(k-np.sum(weight*k)/weight.sum())**2)/weight.sum()
    return 4*math.pi*math.sqrt(wx*wk)


def _signed_root(value):
    return math.copysign(math.sqrt(abs(value)), value)


def _angular_moment(field, components, x, y, center, power, code, extra):
    rx, ry = field.reference_radii
    phase = np.exp(-1j*math.pi/field.wavelength_mm*(x*x/rx + y*y/ry))
    axis = int(code == 27)
    coordinate_axis = 1-axis if extra == 3 else axis
    spacing = (field.dy, field.dx)
    coordinates = (y-center[1], x-center[0])
    factor = field.wavelength_mm/(2*math.pi)
    raw = 0.
    means = np.zeros(2)
    for component in components:
        e = component*phase
        gradient = []
        for dim in (0, 1):
            forward = (np.roll(e, -1, axis=dim)-e)/spacing[dim]
            central = .5*(forward + np.roll(forward, 1, axis=dim))
            gradient.append(central)
            means[dim] -= factor*np.sum((e.conj()*central).imag)/power
            if code != 29 and extra == 1 and dim == axis:
                raw += factor**2*np.sum(abs(forward)**2)/power
        if code == 29:
            raw += 4*factor**2*np.sum((gradient[0].conj()*gradient[1]).real)/power
        elif extra in (2, 3):
            raw -= factor*spacing[axis]/spacing[coordinate_axis]*np.sum(
                coordinates[coordinate_axis]*(e.conj()*gradient[axis]).imag)/power
    if code == 29:
        raw -= means[0]*means[1]
    elif extra == 1:
        raw -= means[axis]**2
    return _signed_root(raw)


def _encircled_radius(radius, weights, width, fraction):
    high = 1.02*float(radius.max())
    if fraction <= 0. or fraction >= 1.:
        return 0. if fraction <= 0. else high
    order = np.argsort(radius, axis=None)
    distances = radius.ravel()[order]
    mass = weights.ravel()[order]
    power = np.r_[0., np.cumsum(mass)]
    first = np.r_[0., np.cumsum(distances*mass)]
    low = previous = low_power = 0.
    high_power = 1.
    # 真机固定两端能量为 0、1，假位法最多 1000 步；半径零处的半像元能量只在中间求值时计入。
    for _ in range(1000):
        current = low+(high-low)*(fraction-low_power)/(high_power-low_power)
        if current == 0.:
            return math.nan
        if abs(current-previous) < 1e-4*current:
            break
        a, b = np.searchsorted(distances, (current-width/2, current+width/2))
        enclosed = power[a]+((current+width/2)*(power[b]-power[a])-(first[b]-first[a]))/width
        if enclosed == fraction:
            break
        if enclosed > fraction:
            high, high_power = current, enclosed
        else:
            low, low_power = current, enclosed
        previous = current
    return current


def _fiber(plane, receiver):
    if isinstance(plane, IncoherentPlane):
        one, two = (_fiber(state, receiver) for state in plane.states)
        system = .5*(one.system_efficiency + two.system_efficiency)
        coupling = .5*(one.coupling + two.coupling)
        return PopFiberCoupling(system, coupling/system if system else 0., coupling, 0j, 0j)
    return pop_fiber_overlap(plane.field, gaussian_receiver(plane.field, *receiver))


def pop_data(plane, code, extra=0., *, receiver_waists=None, beam_center=(0., 0., 0.)):
    """从一个 POP 采样面读取 POPD；束心是主光线的局部交点，接收腰与坐标均以 mm 计。"""
    code = operator.index(code)
    if not math.isfinite(extra):
        raise ValueError("POPD requires a finite auxiliary value")
    if code in (0, 1, 2, 60, 61, 62, 63):
        if receiver_waists is None:
            return 0.
        result = _fiber(plane, receiver_waists)
        if code <= 2:
            return (result.coupling, result.system_efficiency, result.receiver_efficiency)[code]
        value = result.ex if code < 62 else result.ey
        if code % 2:
            return np.angle(value)
        return abs(value)/result.system_efficiency if result.system_efficiency else 0.
    if 5 <= code <= 10:
        pilot = plane.pilot_x if code < 8 else plane.pilot_y
        return (pilot.position, pilot.rayleigh, pilot.waist)[(code-5) % 3]
    if 11 <= code <= 13:
        return beam_center[code-11]
    field = plane.field
    components = (field.ex,) if field.ey is None else (field.ex, field.ey)
    intensity = _intensity(components)
    total = intensity.sum()
    if code == 3:
        return total*field.dx*field.dy
    if code == 4:
        return np.max(intensity)
    if total == 0:
        return 0.
    if code in (25, 26):
        return _m_squared(plane, int(code == 25), components)
    if 30 <= code <= 32:
        values = intensity[intensity > 0.]
        return (np.mean, np.std, np.ptp)[code-30](values)
    if 33 <= code <= 35:
        w = abs(field.ex)**2
        mask = w > 0.
        if not np.any(mask):
            return 0.
        angles = np.angle(field.ex[mask])
        mean = np.average(angles, weights=w[mask])
        return (mean, math.sqrt(np.average((angles-mean)**2, weights=w[mask])), np.ptp(angles))[code-33]
    ny, nx = intensity.shape
    x = field.x_min + np.arange(nx)*field.dx
    y = (field.y_min + np.arange(ny)*field.dy)[:, None]
    weights = intensity/total
    cx, cy = (np.sum(weights*c) for c in (x, y))
    if code in (21, 22):
        return (cx, cy)[code-21]
    vx, vy = (np.sum(weights*(c-mean)**2) for c, mean in ((x, cx), (y, cy)))
    cov = np.sum(weights*(x-cx)*(y-cy))
    if code in (23, 24):
        if int(extra) == 1:
            diff = math.copysign(math.hypot(vx-vy, 2*cov), vx-vy)
            return math.sqrt(max(0., 2*(vx+vy+(diff if code == 23 else -diff))))
        return 2*math.sqrt((vx, vy)[code-23])
    if code in (27, 28, 29):
        selector = int(extra)
        if selector == 0:
            return _signed_root((vx, vy, cov)[code-27])
        if 1 <= selector <= (1 if code == 29 else 3):
            return _angular_moment(field, components, x, y, (cx, cy), total, code, selector)
    if code in (40, 41, 42, 50, 51, 52):
        center = ((cx, cy), (0., 0.), (-beam_center[0], -beam_center[1]))[code % 10]
        radius = np.hypot(x-center[0], y-center[1])
        width = math.hypot(field.dx, field.dy)
        if code >= 50:
            return _encircled_radius(radius, weights, width, extra)
        return np.sum(weights*np.clip(.5+(extra-radius)/width, 0., 1.))
    return 0.


def _settings_for(request, field):
    from . import PopSettings

    settings = getattr(request.source, "pop_settings", None)
    if settings is None:
        path = request.lens.path
        if path and any(Path(path).with_suffix(suffix).is_file() for suffix in (".CFG", ".cfg")):
            raise NotImplementedError("reading saved POP settings from a native .CFG requires explicit pop_settings")
        settings = PopSettings()
    if not isinstance(settings, PopSettings):
        raise ValueError("pop_settings must be a PopSettings instance")
    return replace(settings, field=int(field) or settings.field, wave=request.int2 or settings.wave)


def _requested_plane(request, field):
    from . import propagate

    settings = _settings_for(request, field)
    system = request.system(settings.wave)
    plane = propagate(system, settings, end=request.int1 or settings.end)[-1]
    return plane, settings, system


def propagated_ficp(request, field, column):
    """按处方传播至接收面，提供 FICP 的七个数据列。"""
    if getattr(request.source, "pop_settings", None) is None:
        raise NotImplementedError("FICP requires the saved POP receiver settings or explicit pop_settings")
    plane, settings, _ = _requested_plane(request, field)
    if settings.receiver_waists is None:
        return 0.
    return _fiber(plane, settings.receiver_waists).operand(column)


@register("POPD", summary="Physical optics propagation beam, pilot, power, fiber and moment data")
def _popd(request):
    field, code, extra = request.data[:3]
    if not np.isfinite((field, code, extra)).all():
        raise ValueError("POPD requires finite arguments")
    plane, settings, system = _requested_plane(request, field)
    center = (0., 0., 0.)
    if int(code) in (11, 12, 13, 42, 52):
        hit = trace(system, 0., 0., *field_xy(system, settings.field)).at(plane.surface)
        center = tuple(hit[c].item() for c in ("x", "y", "z"))
    return pop_data(plane, int(code), extra, receiver_waists=settings.receiver_waists, beam_center=center)


@register("POPI", summary="Physical optics propagation irradiance, field or phase at a beam pixel")
def _popi(request):
    field, code, pixel = request.data[:3]
    if not np.isfinite((field, code, pixel)).all():
        raise ValueError("POPI requires finite arguments")
    plane, _, _ = _requested_plane(request, field)
    return pop_pixel(plane, int(code), int(pixel))
