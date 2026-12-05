"""几何点列的光线交点、参考点、RMS/GEO 半径和评价函数积分。"""

from __future__ import annotations

import operator
from dataclasses import dataclass
from functools import partial

import numpy as np

from ..zmx import RADIANS_PER_UNIT
from ..registry import register
from ..trace import trace
from .sampling import field_xy, reaches, selection


@dataclass(frozen=True)
class Spot:
    """单个视场的点列；坐标、参考点、RMS/GEO 半径与艾里椭圆半轴使用 unit 指定的单位。"""

    field: int
    focus_mm: float
    intercepts: np.ndarray
    wave_numbers: np.ndarray
    reference: np.ndarray
    rms: float
    geo: float
    airy: tuple[float, float] | None
    unit: str = "mm"


def _grid(density, pattern):
    if density <= 0 or density > 512:
        raise ValueError("pupil sampling must be positive and at most 512")
    limit = int(density)
    if pattern == "hexapolar":
        rings = [np.zeros((1, 2))]
        for j in range(1, limit + 1):
            angle = np.arange(6 * j) * (np.pi / (3 * j))
            rings.append(np.column_stack((np.cos(angle), np.sin(angle))) * (j / density))
        return np.concatenate(rings)
    if pattern == "square":
        u = np.arange(-limit, limit + 1, dtype=float)
    elif pattern == "midpoint":
        u = np.arange(-limit, limit, dtype=float) + .5
    elif pattern == "dithered":
        raise NotImplementedError("the Dithered spot pupil sequence has not been reconciled")
    else:
        raise ValueError(f"unknown ray pattern {pattern}")
    x, y = np.meshgrid(u, u)
    keep = x*x + y*y <= density*density
    return np.column_stack((x[keep], y[keep])) / density


def _hits(system, pupil, hx, hy, surf, *, apertures=True, focus=0., angular_unit=None):
    b = trace(system, np.r_[0., pupil[:, 0]], np.r_[0., pupil[:, 1]], hx, hy)
    k = b.surface_index.index(surf)
    mask = reaches(b, surf, apertures)[1:]
    pts = np.column_stack((b.x[:, k], b.y[:, k]))
    if angular_unit:
        pts = b.image_angles() / RADIANS_PER_UNIT[angular_unit]
    if focus:
        if system.items[k].shape.vertex_curvature("y") or system.items[k].surface.type != "STANDARD":
            raise NotImplementedError("through focus requires a planar standard image")
        pts += focus * np.column_stack((b.l[:, k], b.m[:, k])) / b.n[:, k, None]
    return pts[1:][mask], pts[0] if reaches(b, surf, False)[0] else None, mask


def working_f_numbers(system, hx, hy):
    """(弧矢、子午) 工作 F 数。各方向用两条边缘光线相对主光线的正弦孔径求和。"""
    rays = trace(system, [0, 1, -1, 0, 0], [0, 0, 0, 1, -1], hx, hy)
    if np.any(rays.error):
        raise ValueError("a marginal ray does not reach the image")
    d = np.column_stack((rays.l[:, -1], rays.m[:, -1], rays.n[:, -1]))
    sines = np.linalg.norm(np.cross(d[1:], d[0]), axis=1).reshape(2, 2)
    na = abs(system.n_before(len(system.items) - 1)) * sines.sum(axis=1)
    if np.any(na == 0):
        raise ValueError("zero image cone")
    return tuple(1 / na)


def standard_spot(lens, *, field=0, wave=0, density=6, pattern="hexapolar", reference="chief",
                  surface=None, focus_mm=0., airy=False):
    """返回所选视场的点列。0 选全部视场或波长，默认六环、主光线参考；也支持 centroid、middle、vertex。"""
    unit = lens.afocal_unit
    if unit and (airy or focus_mm or (surface is not None and surface != lens.surfaces[-1].index)):
        raise NotImplementedError("afocal intermediate, through-focus or Airy spot")
    if unit in ("radians", "milliradians"):
        unit = "microradians"
    if unit == "arcminutes":
        unit = "arcseconds"
    fields, systems = selection(lens, field, wave)
    density = operator.index(density)
    if not 3 <= density <= 512 or not np.isfinite(focus_mm):
        raise ValueError("require a density of 3–512 and a finite focus offset")
    if reference not in ("chief", "centroid", "middle", "vertex"):
        raise ValueError("unknown spot reference")
    ref = systems[wave or lens.primary_wave]
    surface = ref.items[-1].index if surface is None else surface
    weights = {w: s.lens.active_wavelengths[w-1][1] for w, s in systems.items()}
    if not all(np.isfinite(a) and a >= 0 for a in weights.values()) or max(weights.values()) <= 0:
        raise ValueError("invalid wavelength weights")
    pupils = {w: _grid(density * np.sqrt(a / max(weights.values())), pattern) for w, a in weights.items() if a > 0}
    if airy and surface != ref.items[-1].index:
        raise NotImplementedError("Airy ellipse at an intermediate surface")
    result = []
    for f, hx, hy in fields:
        samples, waves = [], []
        chief = None
        for w, s in systems.items():
            if w not in pupils and s is not ref:
                continue
            pupil = pupils[w] if w in pupils else np.empty((0, 2))
            xy, center, _ = _hits(s, s.equal_flux_pupil(pupil), hx, hy, surface, focus=focus_mm, angular_unit=unit)
            samples.append(xy)
            waves.append(np.full(len(xy), w, dtype=int))
            if s is ref:
                chief = center
        hits = np.concatenate(samples)
        if not len(hits):
            raise ValueError(f"no rays reach surface {surface} at field {f}")
        if reference == "chief":
            center = chief
            if center is None:
                raise ValueError("chief ray lost")
        elif reference == "centroid":
            center = np.mean(hits, axis=0)
        elif reference == "middle":
            center = (hits.min(axis=0) + hits.max(axis=0)) / 2
        else:
            center = np.zeros(2)
        r2 = ((hits - center)**2).sum(axis=1)
        radii = tuple(1.22e-3 * ref.wavelength * a for a in working_f_numbers(ref, hx, hy)) if airy else None
        result.append(Spot(f, focus_mm, hits, np.concatenate(waves), center, np.sqrt(r2.mean()), np.sqrt(r2.max()), radii, unit or "mm"))
    return result


def through_focus_spot(lens, delta_um=50., **settings):
    """按 −2、−1、0、1、2 倍步长分别给出点列。步长单位 µm。"""
    return [spot for offset in range(-2, 3) for spot in standard_spot(lens, focus_mm=offset * delta_um / 1000, **settings)]


def full_field_spot(lens, exaggerate=1., *, field=0, **settings):
    """以首个视场的参考点为原点，返回各视场光线的共同平面坐标（mm）。"""
    if not np.isfinite(exaggerate) or exaggerate <= 0:
        raise ValueError("exaggerate must be finite and positive")
    spots = standard_spot(lens, field=field, **settings)
    origin = spots[0] if spots[0].field == 1 else standard_spot(lens, field=1, **settings)[0]
    return {s.field: s.reference - origin.reference + exaggerate * (s.intercepts - s.reference) for s in spots}


def _rms(request, *, gaussian, centroid):
    n = request.int1
    if not 1 <= n <= (20 if gaussian else 512):
        raise ValueError("pupil sampling out of range")
    hx, hy = request.data[:2]
    if gaussian:
        node, wt = np.polynomial.legendre.leggauss(n)
        angle = np.pi / 2 - (np.arange(2*n) + .5) * np.pi / n
        pupil = (np.sqrt((node + 1) / 2)[:, None, None] * np.column_stack((np.cos(angle), np.sin(angle)))).reshape(-1, 2)
        weights = np.repeat(wt, 2*n)
    else:
        pupil = _grid(n, "midpoint")
        weights = np.ones(len(pupil))
    coords, mass = [], []
    reference_wave = request.wave(request.int2)
    center = None
    for w in ([reference_wave] if request.int2 else range(1, len(request.lens.active_wavelengths)+1)):
        system = request.system(w)
        pts, chief, ok = _hits(system, pupil, hx, hy, system.items[-1].index, apertures=not gaussian, angular_unit=request.lens.afocal_unit)
        coords.append(pts)
        mass.append(weights[ok] * system.pupil_weight(*pupil[ok].T) * system.lens.active_wavelengths[w-1][1])
        if w == reference_wave:
            center = chief
    pts, weight = np.concatenate(coords), np.concatenate(mass)
    if not len(pts) or weight.sum() <= 0:
        raise ValueError("no weighted rays reach the image")
    axial_single = gaussian and n == 1 and hx == 0 and all(x == 0 for x, _, _ in request.lens.fields)
    if centroid and not axial_single:
        center = np.average(pts, axis=0, weights=weight)
    if center is None:
        raise ValueError("chief ray lost")
    return np.sqrt(np.average(((pts-center)**2).sum(axis=1), weights=weight))


for _name in ("RSCE", "RSCH", "RSRE", "RSRH"):
    register(_name, summary="均方根光斑半径（有焦 mm，无焦用系统角度单位）；Int1 环数或每象限取样，Int2 波长，Data1/2 归一化视场", reconciled=True)(
        partial(_rms, gaussian=_name[2] == "C", centroid=_name[-1] == "E"))


def _centroid(request, name):
    if name.startswith("CE"):
        f, pol, n = request.data[:3]
        if not f.is_integer():
            raise ValueError("field must be an integer")
        h = field_xy(request.system(), int(f))
    else:
        h = request.data[:2]
        pol, n = request.data[2:4]
    if not n.is_integer() or n < 1:
        raise ValueError("Samp must be a positive integer")
    if pol:
        raise NotImplementedError("polarized centroid")
    pupil = _grid(int(n), "square")
    mass, moment = 0., np.zeros(2)
    angular = name.startswith("CNA")
    for w in ([request.wave(request.int2)] if request.int2 else range(1, len(request.lens.active_wavelengths) + 1)):
        s = request.system(w)
        surface = request.int1 or s.items[-1].index
        rays = trace(s, *pupil.T, *h)
        k = rays.surface_index.index(surface)
        valid = reaches(rays, surface)
        xy = np.column_stack((rays.l[:, k], rays.m[:, k]) if angular else (rays.x[:, k], rays.y[:, k]))
        weight = s.lens.active_wavelengths[w - 1][1]
        weights = weight * s.pupil_weight(*pupil[valid].T)
        mass += weights.sum()
        moment += (xy[valid] * weights[:, None]).sum(axis=0)
    if mass <= 0:
        raise ValueError("no weighted rays reach the surface")
    mean = moment / mass
    component = mean[int(name.endswith("Y"))]
    if angular:
        return np.arctan2(component, np.sqrt(max(0., 1 - mean @ mean)))
    return component


def _f_number(request, axis):
    s = request.system(request.int2)
    return working_f_numbers(s, *field_xy(s, request.int1))[axis]


for _name in ("CENX", "CENY", "CNPX", "CNPY", "CNAX", "CNAY"):
    _field_args = "Field, Pol?, Samp" if _name.startswith("CE") else "Hx, Hy, Pol?, Samp"
    register(_name, summary=f"质心位置或角度；Int1 Surf, Int2 Wave, {_field_args}", reconciled=True)(partial(_centroid, name=_name))

for _axis, _name in enumerate(("SFNO", "TFNO")):
    register(_name, summary="弧矢或子午工作 F 数；Int1 视场编号，Int2 波长", reconciled=True)(partial(_f_number, axis=_axis))
