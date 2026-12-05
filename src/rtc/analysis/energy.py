"""几何包围能量与基于方格光线的几何 MTF。"""

from __future__ import annotations

import math
import operator
from dataclasses import replace
from functools import partial

import numpy as np
from scipy.interpolate import CubicSpline
from scipy.special import j0, j1

from ..registry import register
from ..trace import trace
from ..zmx import RADIANS_PER_UNIT
from .sampling import field_xy, reaches, require_focal, selection
from .spot import _grid, _hits, working_f_numbers


def _sampling(size):
    size = operator.index(size)
    if size not in (32, 64, 128, 256, 512, 1024):
        raise ValueError("sample_size must be a power of two from 32 to 1024")
    return size / 2


def _radius(xy, shape):
    if shape == "encircled":
        return np.hypot(xy[:, 0], xy[:, 1])
    if shape == "ensquared":
        return np.max(abs(xy), axis=1)
    return abs(xy[:, 0 if shape == "x" else 1])


def _scale_to_fit(radius):
    if radius == 0:
        raise ValueError("auto scale is undefined for a zero-size spot")
    decade = 10 ** np.floor(np.log10(radius))
    return next(k * decade for k in (1, 2, 5, 10) if k * decade >= radius)


def _energy_nodes(distances, mass, limit):
    nodes = np.arange(100) * (limit / 99.)
    order = np.argsort(distances)
    sums = np.r_[0., np.cumsum(mass[order])]
    fractions = sums[np.searchsorted(distances[order], nodes, side="right")] / sums[-1]
    fractions[0] = 0.
    return nodes, fractions


def geometric_encircled_energy(lens, *, field=0, wave=0, sample_size=64, shape="encircled",
                               reference="centroid", max_radius_um=0., max_angle=0., diffraction_limit=True,
                               experimental=False):
    """返回距离（有焦用 µm，无焦用系统角度单位）和各视场能量比例，支持 encircled、ensquared、x、y 以及 chief、centroid、vertex。
    有焦圆形衍射修正在质心参考、显式物理半径下支持单色或非等权多色；这两类的自动量程及其他参考点需 experimental=True。
    """
    if lens.afocal_unit and (diffraction_limit or reference != "centroid" or shape != "encircled"):
        raise NotImplementedError("afocal energy requires encircled centroid sampling without diffraction scaling")
    if (lens.afocal_unit and max_radius_um) or (not lens.afocal_unit and max_angle):
        raise ValueError("use max_angle for afocal energy and max_radius_um for focal energy")
    limit = max_angle if lens.afocal_unit else max_radius_um
    pupil = _grid(_sampling(sample_size), "square")
    if shape not in ("encircled", "ensquared", "x", "y") or reference not in ("chief", "centroid", "vertex"):
        raise ValueError("unknown energy shape or reference")
    if not np.isfinite(limit) or limit < 0:
        raise ValueError("maximum radius must be finite and non-negative")
    if diffraction_limit and shape != "encircled":
        raise NotImplementedError("diffraction scaling for ensquared and line energy has not been reconciled")
    if (diffraction_limit and not experimental and (not limit or reference != "centroid")
            and (wave or len({wt for _, wt in lens.active_wavelengths}) > 1)):
        raise NotImplementedError("monochromatic or unequal-weight diffraction-scaled energy requires a centroid "
                                  "reference and a specified radius, or experimental=True")
    fields, systems = selection(lens, field, wave)
    samples = {}
    extent = 0.
    for f, hx, hy in fields:
        points, masses, products, wave_weights = [], [], [], []
        chief = None
        for w, sys in systems.items():
            wt = sys.lens.active_wavelengths[w-1][1]
            if wt < 0 or not np.isfinite(wt):
                raise ValueError("wavelength weights must be finite and nonnegative")
            hits, ray, valid = _hits(sys, pupil, hx, hy, sys.items[-1].index, angular_unit=lens.afocal_unit)
            if w == (wave or sys.lens.primary_wave):
                chief = ray
            if wt:
                points.append(hits)
                masses.append(wt * sys.pupil_weight(*pupil[valid].T))
                if diffraction_limit:
                    aperture = np.mean(1 / np.array(working_f_numbers(sys, hx, hy)))
                    products.append(sys.wavelength / aperture)
                    wave_weights.append(wt)
        if not masses or not any(m.size for m in masses):
            raise ValueError("no weighted rays reach the image")
        xy, mass = np.concatenate(points), np.concatenate(masses)
        centroid = np.average(xy, weights=mass, axis=0)
        center = {"centroid": chief if lens.afocal_unit else centroid, "vertex": np.zeros(2), "chief": chief}[reference]
        if center is None:
            raise ValueError("chief ray lost")
        scale = 1. if lens.afocal_unit else 1000.
        distances = _radius((xy - center) * scale, shape)
        if not limit:
            extent = max(extent, distances.max() if lens.afocal_unit else _radius((xy - centroid) * scale, shape).max())
        samples[f] = (distances, mass, products, wave_weights)

    limit = limit or _scale_to_fit(extent)
    axis = np.arange(396) * (limit / 396.)
    energy = {}
    for f, (distances, mass, products, wave_weights) in samples.items():
        nodes, fractions = _energy_nodes(distances, mass, limit)
        if diffraction_limit:
            u = np.pi * nodes / np.array(products)[:, None]
            factors = np.average(1 - j0(u)**2 - j1(u)**2, axis=0, weights=wave_weights)
            fractions *= factors
        energy[f] = np.maximum.accumulate(np.clip(CubicSpline(nodes, fractions, bc_type="natural")(axis), 0., 1.))
    return axis, energy


def _pupil_grids(systems, size):
    density = _sampling(size)
    weights = {w: sys.lens.active_wavelengths[w-1][1] for w, sys in systems.items()}
    if min(weights.values()) < 0 or not all(np.isfinite(wt) for wt in weights.values()) or not max(weights.values()):
        raise ValueError("invalid wavelength weights")
    return {w: _grid(density * np.sqrt(wt / max(weights.values())), "square") for w, wt in weights.items() if wt}


def geometric_cutoff(system, hx, hy):
    """几何 MTF 在两个局部像面方向上的衍射截止频率。"""
    if system.lens.afocal_unit:
        return system.angular_frequency_cutoff()
    c = trace(system, 0., 0., hx, hy)
    if c.error[0]:
        raise ValueError("chief ray lost")
    x, y, z = c.l[0, -1], c.m[0, -1], c.n[0, -1]
    projected = np.sqrt(1 - np.square([y, x]))
    return 1000. * abs(z) / (system.wavelength * np.array(working_f_numbers(system, hx, hy)) * projected)


def _field_mtf(systems, grids, hx, hy, frequency, diffraction, freeze=False):
    otf = np.zeros((len(frequency), 2), dtype=complex)
    count = 0
    for w, pupil in grids.items():
        sys = systems[w]
        block = trace(sys, *sys.equal_flux_pupil(pupil).T, hx, hy)
        valid = reaches(block, sys.items[-1].index)
        if freeze:
            for j, item in enumerate(sys.items):
                if not item.surface.aperture_code and item.semi:
                    valid &= np.hypot(block.x[:, j], block.y[:, j]) <= item.semi + 1e-12
        if sys.lens.afocal_unit:
            hits = block.image_angles()[valid] / RADIANS_PER_UNIT[sys.lens.afocal_unit]
        else:
            hits = np.column_stack((block.x[valid, -1], block.y[valid, -1]))
        count += len(hits)
        if diffraction:
            u = np.minimum(1., frequency[:, None] / geometric_cutoff(sys, hx, hy))
            factor = (2 / np.pi) * (np.arccos(u) - u*np.sqrt(1 - u*u))
        for i, freq in enumerate(frequency):
            response = np.sum(np.exp(2j * np.pi * freq * hits), axis=0)
            otf[i] += response * factor[i] if diffraction else response
    if not count:
        raise ValueError("no rays reach the image")
    return abs(otf) / count


def geometric_mtf(lens, frequency, *, field=0, wave=0, sample_size=64, diffraction_limit=True):
    """在指定频率（有焦为 cycles/mm，无焦为每系统角度单位的周期数）追迹，按场点返回 (S, T)。默认乘各波长的圆孔衍射 MTF。"""
    if lens.afocal_unit and diffraction_limit:
        raise NotImplementedError("afocal geometric MTF diffraction scaling")
    if not np.isfinite(frequency) or frequency < 0:
        raise ValueError("frequency must be finite and non-negative")
    fields, systems = selection(lens, field, wave)
    grids = _pupil_grids(systems, sample_size)
    frequencies = np.array([frequency])
    return {f: tuple(_field_mtf(systems, grids, hx, hy, frequencies, diffraction_limit)[0]) for f, hx, hy in fields}


def _display_mtf(nodes, values, axis):
    # 窗口右端等价于接回 (0, 0) 的自然样条，即 y''(L) = 3/L * (y'(L) - y(L)/L)。
    natural = CubicSpline(nodes, values, axis=0, bc_type="natural")
    unit = CubicSpline(nodes, np.zeros(len(nodes)), bc_type=("natural", (2, 1.)))
    limit = nodes[-1]
    gain = 3. / limit
    curvature = gain * (natural(limit, 1) - values[-1]/limit) / (1. - gain*unit(limit, 1))
    return natural(axis) + np.multiply.outer(unit(axis), curvature)


def geometric_mtf_curve(lens, *, field=0, wave=0, sample_size=64, max_frequency=0., diffraction_limit=True):
    """返回频率轴（有焦为 cycles/mm，无焦为每系统角度单位的周期数）和每个视场的 (S, T) 曲线，默认将 60 个物理节点插值到 300 点。"""
    if lens.afocal_unit and diffraction_limit:
        raise NotImplementedError("afocal geometric MTF diffraction scaling")
    if not np.isfinite(max_frequency) or max_frequency < 0:
        raise ValueError("max_frequency must be finite and non-negative")
    fields, systems = selection(lens, field, wave)
    grids = _pupil_grids(systems, sample_size)
    if not max_frequency:
        all_fields, primary = selection(lens, 0, lens.primary_wave)
        system = primary[lens.primary_wave]
        shortest = min(um for um, wt in system.lens.active_wavelengths if wt > 0)
        if lens.afocal_unit:
            cutoff = geometric_cutoff(system, 0., 0.) * system.wavelength / shortest
        else:
            fastest = min(min(working_f_numbers(system, hx, hy)) for _, hx, hy in all_fields)
            cutoff = 1000. / (shortest * fastest)
        step = 10. ** (np.floor(np.log10(cutoff)) - 1)
        max_frequency = step*np.ceil(cutoff/step)
    nodes = np.linspace(0., max_frequency, 60)
    axis = np.linspace(0., max_frequency, 300)
    curves = {}
    for f, hx, hy in fields:
        values = _field_mtf(systems, grids, hx, hy, nodes, diffraction_limit)
        curves[f] = np.clip(_display_mtf(nodes, values, axis), 0., 1.).T
    return axis, curves


def geometric_mtf_vs_field(lens, frequencies=(10., 20., 30., 40., 50., 60.), *, wave=0, sample_size=64,
                           field_density=10, scan="+y", diffraction_limit=True, remove_vignetting=True):
    """返回归一化视场和每个频率的 (S, T) 曲线，默认沿 +Y 扫描十个视场节点。"""
    require_focal(lens)
    density = operator.index(field_density)
    frequencies = np.asarray(frequencies, dtype=float)
    if not 2 <= density <= 100 or scan not in ("+y", "-y", "+x", "-x"):
        raise ValueError("invalid field density or scan direction")
    if frequencies.ndim != 1 or not 1 <= len(frequencies) <= 6 or np.any(~np.isfinite(frequencies) | (frequencies < 0)):
        raise ValueError("require one to six finite non-negative frequencies")
    freeze = remove_vignetting and np.any(lens.vignetting)
    _, systems = selection(replace(lens, vignetting=[]) if freeze else lens, 0, wave)
    grids = _pupil_grids(systems, sample_size)
    nodes = np.linspace(0., 1., density)
    axis = np.linspace(0., 1., 300)
    physical = []
    for height in nodes:
        h = height if scan[0] == "+" else -height
        hx, hy = (0., h) if scan[1] == "y" else (h, 0.)
        physical.append(_field_mtf(systems, grids, hx, hy, frequencies, diffraction_limit, freeze))
    curves = _display_mtf(nodes, np.array(physical), axis)
    return axis, {freq: curves[:, i].T for i, freq in enumerate(frequencies)}


def _mtf(request, name):
    f, frequency, no_scale, grid = request.data[:4]
    if not f.is_integer() or f < 1 or not 1 <= request.int1 <= 6:
        raise ValueError("invalid field number or sampling")
    if grid != 1:
        raise NotImplementedError("only rectangular-grid geometric MTF has been reconciled")
    f = int(f)
    s, t = geometric_mtf(request.lens, frequency, field=f, wave=request.int2, sample_size=16 << request.int1,
                         diffraction_limit=not no_scale)[f]
    return {"GMTS": s, "GMTT": t, "GMTA": (s+t)/2, "GMTN": min(s, t), "GMTX": max(s, t)}[name]


for _name in ("GMTA", "GMTS", "GMTT", "GMTN", "GMTX"):
    register(_name, reconciled=True, summary="几何 MTF。Int1 采样、Int2 波长、Data 视场/频率/禁用衍射缩放/方格")(partial(_mtf, name=_name))


def _energy_operand(request, name):
    f, value, kind, ref, no_limit = request.data[:5]
    if not 1 <= request.int1 <= 6 or not f.is_integer() or not 1 <= f <= len(request.lens.fields):
        raise ValueError("invalid sampling or field")
    if kind not in (1, 2, 3, 4) or ref not in (0, 1, 2, 3):
        raise ValueError("invalid energy shape or reference")
    if not np.isfinite(value) or value < 0 or (name == "GENC" and not 0 < value < 1):
        raise ValueError("require a non-negative distance or an energy fraction strictly between 0 and 1")
    if not no_limit:
        raise NotImplementedError("diffraction-scaled energy operands have not been reconciled")
    require_focal(request.lens)
    primary = request.wave(request.int2)
    system = request.system(primary)
    hx, hy = field_xy(system, int(f))
    pupil = _grid(_sampling(16 << request.int1), "square")
    waves = [primary] if request.int2 else range(1, len(request.lens.active_wavelengths) + 1)
    points, weights = [], []
    chief = None
    for w in waves:
        sys = request.system(w)
        xy, center, valid = _hits(sys, pupil, hx, hy, sys.items[-1].index)
        weight = sys.lens.active_wavelengths[w-1][1]
        if not np.isfinite(weight) or weight < 0:
            raise ValueError("invalid wavelength weight")
        if weight:
            points.append(xy)
            weights.append(weight * sys.pupil_weight(*pupil[valid].T))
        if w == primary:
            chief = center
    if not weights or not any(w.size for w in weights):
        raise ValueError("no weighted rays reach the image")
    xy, mass = np.concatenate(points), np.concatenate(weights)
    centroid = np.average(xy, axis=0, weights=mass)
    reference = (chief, centroid, np.zeros(2), (xy.min(axis=0)+xy.max(axis=0))/2)[int(ref)]
    if reference is None:
        raise ValueError("chief ray lost")
    shape = ("encircled", "x", "y", "ensquared")[int(kind)-1]
    distances = _radius((xy - reference)*1000., shape)
    extent = distances.max()
    if extent == 0:
        raise ValueError("zero spot extent")
    limit = 1.05*extent
    if ref != 2:
        radial = _radius((xy-centroid)*1000., "encircled").max()
        airy = 1.22 * system.wavelength * np.mean(working_f_numbers(system, hx, hy))
        if radial <= airy:
            raise NotImplementedError("automatic operand scale for a sub-Airy spot is unresolved")
        frame = _scale_to_fit(radial)
        if extent <= frame <= 2*extent:
            limit = frame
    nodes, fractions = _energy_nodes(distances, mass, limit)
    spline = CubicSpline(nodes, fractions, bc_type="natural")
    if name == "GENF":
        return max(0., float(spline(min(value, limit))))
    if not math.isfinite(limit):
        raise ValueError("GENC search range is not finite")
    low, high = 0., limit
    while True:
        middle = (low+high)/2
        if spline(middle) < value:
            low = middle
        else:
            high = middle
        # 半径大到相邻浮点数相差超过 1e-4 时区间缩不到 1e-4
        if high-low <= max(.0001, 2*math.ulp(middle)):
            return middle


for _name in ("GENC", "GENF"):
    register(_name, reconciled=True, summary="几何能量。Int1 采样、Int2 波长、Data 视场/比例或距离/形状/参考/禁用衍射修正")(
        partial(_energy_operand, name=_name))
