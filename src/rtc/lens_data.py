"""镜头数据操作数；范围边界逐面返回，便于优化器分别约束各面。"""

from __future__ import annotations

import math
from dataclasses import replace
from functools import partial

import numpy as np

from . import geometry
from .material.agf import Glass
from .material.types import Model
from .material.medium import CatalogGlass, ModelGlass
from .registry import register
from .system import Item

EDGE_RANGE = {"MNET": "all", "MNEG": "glass", "MNEA": "air", "MXET": "all", "MXEG": "glass", "MXEA": "air",
              "XNET": "all", "XNEG": "glass", "XNEA": "air", "XXET": "all", "XXEG": "glass", "XXEA": "air"}
CENTER_RANGE = {"MNCT": "all", "MNCG": "glass", "MNCA": "air", "MXCT": "all", "MXCG": "glass", "MXCA": "air"}
GLASS_RANGE = {"MNAB": "vd", "MXAB": "vd", "MNIN": "nd", "MXIN": "nd", "MNPD": "dpgf", "MXPD": "dpgf"}
RANGES = set(EDGE_RANGE) | set(CENTER_RANGE) | set(GLASS_RANGE) | {"MNCV", "MXCV", "MNSD", "MXSD", "MNDT", "MXDT", "RGLA"}
SINGLE = {"DMGT": "DMVA", "DMLT": "DMVA", "ETGT": "ETVA", "ETLT": "ETVA", "TTGT": "TTVA", "TTLT": "TTVA"}
BOUNDARIES = {op: "<" if op.startswith(("MX", "XX")) or op.endswith("LT") else ">" for op in RANGES | set(SINGLE) | {"FTGT", "FTLT"}}
BOUNDARIES["ZTHI"] = BOUNDARIES["RGLA"] = "<"
MECHANICAL_LIMITS = {"OMMI": ">", "OMMX": "<"}
BOUNDARIES.update(MECHANICAL_LIMITS)
SUMS = {"TGTH", "CVOL", "TMAS", "VOLU"}
AXES = ((0, 1), (1, 0), (0, -1), (-1, 0))


def _mode(value):
    if value not in (0, 1):
        raise ValueError(f"Mode must be 0 or 1, got {value}")
    return int(value)


def _radius(item, mode):
    return item.semi if mode else item.surface.mech_semi_diameter


def _axis(code):
    if code not in range(4):
        raise ValueError(f"Code must be 0, 1, 2 or 3, got {code}")
    return AXES[int(code)]


def _sag(item, height, axis):
    h = np.minimum(height, item.semi)
    values = item.shape.sag(axis[0] * h, axis[1] * h)[0]
    if not np.all(np.isfinite(values)):
        raise ValueError(f"surface {item.index} has no sag at the requested aperture")
    return values


def _circular_edge(item):
    s = item.surface
    if s.aperture_code == 1 and s.ap_min == s.ap_dx == s.ap_dy == 0 and 0 < s.ap_max < item.semi:
        return replace(item, semi=s.ap_max)
    return item


def _edge(a, b, axis, zone, mode):
    scale = min(abs(zone), 1.0) if zone else 1.0
    if not mode:
        a, b = _circular_edge(a), _circular_edge(b)
    heights = [min(_radius(it, mode), it.semi) * scale for it in (a, b)]
    return a.thickness + _sag(b, heights[1], axis) - _sag(a, heights[0], axis)


def _clear_envelope(a, b, axis, mode):
    s, g = (float(_sag(it, _radius(it, mode), axis)) * a.sign for it in (a, b))
    return a.sign * a.thickness + max(g, 0.0) - min(s, 0.0)


def _sampled_thickness(a, b, name, mode, code):
    blank = name == "BLTH"
    if blank and code == 4:
        axes = AXES
    else:
        axes = (_axis(code),)
    radius = min(min(it.semi, _radius(it, mode)) if blank else _radius(it, mode) for it in (a, b))
    heights = np.linspace(0.0, radius, 201)
    fronts, backs = zip(*[(_sag(a, heights, axis), _sag(b, heights, axis)) for axis in axes])
    if blank:
        return a.thickness + a.sign * (np.max(np.asarray(backs) * a.sign) - np.min(np.asarray(fronts) * a.sign))
    thickness = a.thickness + backs[0] - fronts[0]
    return float(np.min(thickness) if name == "FTGT" else np.max(thickness))


def _material(system, i):
    while i >= 1 and system.items[i - 1].reflect:
        i -= 1
    if i:
        medium = system.items[i - 1].medium
        if isinstance(medium, CatalogGlass):
            return medium.glass
        if isinstance(medium, ModelGlass):
            return medium.spec
    return None


def _cartesian_volume(a, b, mode):
    ra, rb = (_radius(it, mode) for it in (a, b))
    if min(ra, rb) <= 0:
        return 0.0
    cutoff = min(1.0, a.semi / ra, b.semi / rb)
    previous = None
    for n in (17, 33, 65, 129, 257, 513, 1025):
        c = 2 * (np.arange(n) + 0.5) / n - 1.0
        ix, iy = np.nonzero(c[:, None]**2 + c**2 <= cutoff**2)
        x, y = c[ix], c[iy]
        thickness = a.thickness + b.shape.sag(rb * x, rb * y)[0] - a.shape.sag(ra * x, ra * y)[0]
        if np.any(a.sign * thickness < 0):
            raise NotImplementedError("Cartesian volume of intersecting faces is unverified")
        volume = a.sign * float(np.sum(thickness)) * ((ra + rb) / n)**2 * 1e-3
        if previous is not None and abs(volume - previous) <= 0.001 * abs(volume):
            return volume
        previous = volume
    raise NotImplementedError("Cartesian volume did not converge on the verified sampling grids")


def _radial_volume(a, b, mode):
    small, large = sorted((a.semi, b.semi))

    def ring(lo, hi, intervals, thickness):
        h = np.linspace(lo, hi, intervals + 1)
        value = h * abs(thickness(h))
        weighted = value[0] + value[-1] + 4 * value[1:-1:2].sum() + 2 * value[2:-1:2].sum()
        return weighted * 2 * (hi - lo) / (3 * intervals)

    def inner(h):
        return a.thickness + _sag(b, h, AXES[0]) - _sag(a, h, AXES[0])

    area_thickness = ring(0.0, small, 120, inner)
    if small == large:
        radius = max(_radius(it, mode) for it in (a, b))
        return math.pi * abs(area_thickness + a.sign * (radius**2 - large**2) * inner(large)) * 1e-3

    def outer(h):
        if a.semi > b.semi:
            return a.thickness - _sag(a, h, AXES[0])
        return a.thickness + _sag(b, h, AXES[0]) - _sag(a, small, AXES[0])

    # 真机异径时另对外环作 32 段 Simpson 积分，机械平边按净口径处的周长计。
    area_thickness += ring(small, large, 32, outer)
    mechanical = max(_radius(it, 0) for it in (a, b))
    area_thickness += 2 * large * (mechanical - large) * abs(outer(large))
    return math.pi * area_thickness * 1e-3


def _volume(a, b, mode):
    if not mode:
        if {a.surface.aperture_code, b.surface.aperture_code} in ({0, 4}, {0, 6}):
            return 0.0
        a, b = _circular_edge(a), _circular_edge(b)
    for item, other in ((a, b), (b, a)):
        s = item.surface
        if (s.aperture_code == 2 and s.ap_min == s.ap_dx == s.ap_dy == 0 and s.ap_max >= _radius(other, mode)
                and other.surface.aperture_code in (0, 1, 10) and other.surface.ap_dx == other.surface.ap_dy == 0):
            return 0.0
        if (s.aperture_code not in (0, 1, 10) or s.ap_min > 0 or s.ap_dx or s.ap_dy
                or s.aperture_code == 1 and s.ap_max != item.semi):
            raise NotImplementedError("volume requires centred, unobscured circular apertures")
    kinds = {item.shape.kind for item in (a, b)}
    if "BICONICX" in kinds and kinds <= {"STANDARD", "EVENASPH", "BICONICX"}:
        return _cartesian_volume(a, b, mode)
    if kinds - {"STANDARD", "EVENASPH"}:
        raise NotImplementedError("volume requires standard, even-aspheric or biconic faces")
    if "EVENASPH" in kinds or any(item.surface.conic for item in (a, b)):
        return _radial_volume(a, b, mode)
    radius = max(_radius(it, mode) for it in (a, b))

    def cap(it):
        r = min(radius, it.semi)
        h = float(_sag(it, r, AXES[0]))
        return h * (radius**2 - r**2 / 2 - h**2 / 6)

    return a.sign * math.pi * (radius**2 * a.thickness + cap(b) - cap(a)) * 1e-3


def _surface_value(system, name, i, code, data):
    a = system.items[i - 1]
    if name in ("GCOS", "GTCE"):
        glass = _material(system, i)
        if not isinstance(glass, Glass):
            return 0.0
        return glass.tce if name == "GTCE" else max(0.0, glass.od[0])
    mode = _mode(data[2] if name == "STHI" else data[1])
    if name == "DMVA":
        return 2 * _radius(a, mode)
    b = system.items[i]
    if name == "ETVA":
        return _edge(a, b, _axis(code), 1.0, mode)
    if name == "TTVA":
        return _clear_envelope(a, b, _axis(code), mode)
    if name == "STHI":
        x, y = data[:2]
        if mode:
            return a.thickness + b.shape.sag(x, y)[0] - a.shape.sag(x, y)[0]
        r = math.hypot(x, y)
        axis = (x / r, y / r) if r else AXES[0]
        return a.thickness + _sag(b, min(r, _radius(b, mode)), axis) - _sag(a, min(r, _radius(a, mode)), axis)
    return _sampled_thickness(a, b, name, mode, data[0] if name == "BLTH" else 0)


def _range_value(system, name, i, data):
    if i:
        a = system.items[i - 1]
    else:
        obj = system.lens.surface(0)
        a = Item(0, obj, geometry.make(obj), min(obj.thickness, 1e10), 1.0, obj.semi_diameter, False, False, 0.0)
    if name in ("MNCV", "MXCV"):
        return a.surface.curvature
    if name in ("MNSD", "MXSD"):
        return a.semi
    material = _material(system, i)
    if name == "RGLA":
        if not isinstance(material, Model):
            return None
        wn, wa, wp = (v or default for v, default in zip(data[:3], (1.0, 1e-4, 100.0)))
        if min(wn, wa, wp) < 0:
            raise ValueError("RGLA weights must be non-negative")
        distances = (wn * (g.nd - material.nd)**2 + wa * (g.vd - material.vd)**2 + wp * (g.dpgf - material.dpgf)**2
                     for cat in system.lens.catalogs for g in system.glasses.glasses(cat)
                     if not g.data_error and not g.reference_error)
        nearest = min(distances, default=None)
        if nearest is None:
            raise NotImplementedError("RGLA requires a loaded glass catalog")
        return math.sqrt(nearest)
    if name in GLASS_RANGE:
        return getattr(material, GLASS_RANGE[name]) if material is not None else None
    if name in ("MNDT", "MXDT"):
        if material is None:
            return None
        if a.thickness == 0:
            raise ValueError(f"surface {i} has zero thickness")
        return 2 * _radius(a, _mode(data[1])) / abs(a.thickness)
    which = CENTER_RANGE.get(name) or EDGE_RANGE[name]
    if (which == "glass" and material is None) or (which == "air" and material is not None):
        return None
    if name in CENTER_RANGE:
        return a.thickness
    b = system.items[i]
    if name.startswith(("MN", "MX")) and (a.surface.type == "COORDBRK" or b.surface.type == "COORDBRK"):
        return None
    if name.startswith(("XN", "XX")) and any(it.shape.kind not in ("STANDARD", "EVENASPH", "PARAXIAL") for it in (a, b)):
        phi = np.arange(16) * (math.tau / 16)
        thickness = _edge(a, b, (np.cos(phi), np.sin(phi)), data[0], _mode(data[1]))
        return np.min(thickness) if name.startswith("XN") else np.max(thickness)
    return _edge(a, b, AXES[0], data[0], _mode(data[1]))


def mechanical_components(lens, name, first, last):
    """机械半口径。原生区间约束把像面号钳到像前面；单面 OMSD 可读取像面。"""
    image = lens.surfaces[-1].index
    if not 0 <= first <= image or (name != "OMSD" and not first <= last <= image):
        raise ValueError(f"{name}: invalid surface range")
    if name == "OMSD":
        indices = (first,)
    else:
        indices = range(min(first, image - 1), min(last, image - 1) + 1)
    nsc = lens.raw.get("MODE", "MODE SEQ").split()[-1] == "NSC"
    values = []
    for i in indices:
        surface = lens.surface(i)
        radius = surface.semi_diameter if surface.type == "NONSEQCO" else surface.mech_semi_diameter
        values.append((i, 0. if nsc else radius))
    return values


def components(system, name, first, last, data):
    """逐面约束实际值，范围内没有符合介质类型的面时返回空表。"""
    bound = len(system.items) - 1
    if name in MECHANICAL_LIMITS:
        return mechanical_components(system.lens, name, first, last)
    if name in RANGES:
        limit = len(system.items) if name in ("MNCV", "MXCV", "MNSD", "MXSD") else bound
        if not (0 <= first <= limit and 0 <= last <= limit):
            raise ValueError(f"{name}: invalid range {first}..{last}")
        return [(i, float(value)) for i in range(first, last + 1)
                if (value := _range_value(system, name, i, data)) is not None]
    name = SINGLE.get(name, name)
    limit = len(system.items) if name in ("DMVA", "GCOS", "GTCE") else bound
    if not 1 <= first <= limit:
        raise ValueError(f"{name}: surface must be between 1 and {limit}")
    return [(first, float(_surface_value(system, name, first, last, data)))]


def _sum(system, name, first, last, data):
    limit = len(system.items) if name == "CVOL" else len(system.items) - 1
    if not 1 <= first <= last <= limit:
        raise ValueError(f"{name}: invalid range {first}..{last}")
    mode = _mode(data[1])
    items = system.items[first - 1:last]
    if name == "CVOL":
        return math.pi * max(_radius(it, mode) for it in items)**2 * (items[-1].vertex_z - items[0].vertex_z)
    result = 0.0
    for a in items:
        glass = _material(system, a.index)
        if name == "TGTH":
            if glass is not None:
                result += abs(a.thickness)
        elif name == "VOLU":
            result += _volume(a, system.items[a.index], mode)
        elif isinstance(glass, Glass):
            result += _volume(a, system.items[a.index], mode) * glass.ed[2]
    return result


def _compute(name, request):
    if name == "OMSD" or name in MECHANICAL_LIMITS:
        values = mechanical_components(request.lens, name, request.int1, request.int2)
        if name == "OMSD":
            return values[0][1]
        clip = min if name == "OMMI" else max
        return sum(clip(0., v) for _, v in values)
    if name == "ZTHI":
        return request.source.thickness_span(request.int1, request.int2)
    system = request.system()
    if name in SUMS:
        return _sum(system, name, request.int1, request.int2, request.data)
    values = components(system, name, request.int1, request.int2, request.data)
    if name in BOUNDARIES:
        clip = min if BOUNDARIES[name] == ">" else max
        return sum(clip(0.0, v) for _, v in values)
    return values[0][1]


def _summary(name):
    if name in MECHANICAL_LIMITS or name == "OMSD":
        return "Mechanical semi-diameter of Surf (OMSD), or range limit over Surf1..Surf2"
    if name in EDGE_RANGE:
        return f"{EDGE_RANGE[name]} edge thickness, Surf1..Surf2, Data1=zone, Data2=mode"
    if name in CENTER_RANGE:
        return f"{CENTER_RANGE[name]} center thickness, Surf1..Surf2"
    if name in GLASS_RANGE:
        return f"glass {GLASS_RANGE[name]}, Surf1..Surf2"
    if name in ("MNCV", "MXCV"):
        return "vertex curvature, Surf1..Surf2"
    if name in ("MNSD", "MXSD"):
        return "clear semi-diameter, Surf1..Surf2"
    if name in ("MNDT", "MXDT"):
        return "glass diameter/thickness ratio, Surf1..Surf2, Data2=mode"
    summary = {
        "DMVA": "surface diameter, Data2=mode",
        "ETVA": "edge thickness, Int2=axis code, Data2=mode",
        "FTGT": "minimum full thickness along +Y, Data2=mode",
        "FTLT": "maximum full thickness along +Y, Data2=mode",
        "TTVA": "total thickness, Int2=axis code, Data2=mode",
        "BLTH": "blank thickness, Data1=axis code, Data2=mode",
        "STHI": "local thickness, Data1=X, Data2=Y, Data3=mode",
        "TGTH": "total glass thickness, Surf1..Surf2",
        "TMAS": "glass mass in grams, Surf1..Surf2, Data2=mode",
        "VOLU": "volume in cubic centimetres, Surf1..Surf2, Data2=mode",
        "CVOL": "cylinder volume in cubic lens units, Surf1..Surf2, Data2=mode",
        "ZTHI": "range of total thickness across configurations, Surf1..Surf2",
        "GCOS": "relative cost of glass after surface",
        "RGLA": "nearest catalog glass distance for model glasses, Surf1..Surf2, Data1..3=nd/Vd/partial dispersion weights",
        "GTCE": "thermal expansion coefficient of glass after surface",
    }
    return summary[SINGLE.get(name, name)]


for _name in BOUNDARIES.keys() | set(SINGLE.values()) | SUMS | {"BLTH", "STHI", "GCOS", "GTCE", "OMSD"}:
    register(_name, summary=_summary(_name), reconciled=True)(partial(_compute, _name))
