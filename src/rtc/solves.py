"""顺序镜头的 LDE 求解，原生记录、单元格依赖及主波长重算。"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, replace

RADIUS = ("Fixed", "Variable", "MarginalRayAngle", "ChiefRayAngle", "SurfacePickup", "MarginalRayNormal", "ChiefRayNormal",
          "Aplanatic", "ElementPower", "CocentricSurface", "CocentricRadius", "FNumber")
THICKNESS = {"MAZH": "MarginalRayHeight", "CHZH": "ChiefRayHeight", "EDGE": "EdgeThickness", "OPDZ": "OpticalPathDifference",
             "TOLE": "Position", "TCOM": "Compensator", "TCOC": "CenterOfCurvature", "TPUP": "PupilPosition"}
COLUMNS = ("radius", "thickness", "material", "semi_diameter", "conic")
COLUMN_CODES = {1: "radius", 2: "thickness", 3: "conic", 4: "semi_diameter", **{5 + i: f"par{i}" for i in range(13)}}


@dataclass(frozen=True)
class Solve:
    kind: str
    value: float = 0.0
    zone: float = 0.0
    reference: int = 0
    scale: float = 1.0
    offset: float = 0.0
    source: int = 0
    native: str = ""
    field: int = 1
    wave: int = 0


def column_order(col):
    return len(COLUMNS) + int(col[3:]) if col.startswith("par") else COLUMNS.index(col)


def _index(value):
    number = float(value)
    if not number.is_integer() or number < 0:
        raise ValueError(f"invalid solve index {value}")
    return int(number)


def read_record(surface, parts):
    """识别独立求解行与曲率、材料、半口径行附带的求解参数；后者仍由面解析器读当前值。"""
    key = parts[0]
    inline = key in ("CURV", "DIAM", "GLAS")
    if inline:
        if len(parts) < 3:
            return False
        code = _index(parts[2])
        if code <= 1 or (key == "GLAS" and code != 2):
            return False
        if key == "CURV" and code < len(RADIUS):
            col = "radius"
            if code == 4:
                solve = Solve("SurfacePickup", reference=_index(parts[3]), scale=float(parts[4]), source=_index(parts[5]))
            elif code in (9, 10):
                solve = Solve(RADIUS[code], reference=_index(parts[3]))
            else:
                solve = Solve(RADIUS[code], value=float(parts[3]))
        elif key == "DIAM" and code in (2, 3):
            col = "semi_diameter"
            solve = Solve("Maximum") if code == 3 else Solve("SurfacePickup", reference=_index(parts[3]), source=_index(parts[4]), scale=float(parts[5]))
        elif key == "GLAS":
            col, solve = "material", Solve("SurfacePickup", reference=_index(parts[3]))
        else:
            col, solve = ("radius" if key == "CURV" else "semi_diameter"), Solve(f"{key} solve code {code}")
    elif key in THICKNESS:
        col, kind = "thickness", THICKNESS[key]
        if key in ("TOLE", "TCOM", "TCOC"):
            solve = Solve(kind, reference=_index(parts[1]), value=float(parts[2]))
        else:
            solve = Solve(kind, value=float(parts[1]), zone=float(parts[2]))
    elif key == "PPAR" and float(parts[2]) == -1:
        if len(parts) != 5 or parts[1] not in ("1", "2", "3", "4"):
            raise ValueError("chief ray PPAR requires parameter 1–4, field and wavelength")
        col = f"par{parts[1]}"
        solve = Solve("PickupChiefRay", field=_index(parts[3]), wave=_index(parts[4]))
    elif key in ("PZUP", "PPAR", "PKUP"):
        if key == "PZUP" and len(parts) != 5:
            raise ValueError("PZUP requires reference, scale, offset and column")
        col = {"PZUP": "thickness", "PKUP": "conic"}.get(key) or f"par{_index(parts[1])}"
        start = 2 if key == "PPAR" else 1
        solve = Solve("SurfacePickup", reference=_index(parts[start]), scale=float(parts[start + 1]),
                      offset=0.0 if key == "PKUP" else float(parts[start + 2]), source=_index(parts[-1]))
    else:
        return False
    surface.solves[col] = replace(solve, native=" ".join(parts[2:] if inline else parts))
    return not inline


def record(column, solve):
    """返回独立求解行，或内嵌在 CURV、DIAM、GLAS 当前值之后的字段。"""
    if solve.native:
        return solve.native
    kind = solve.kind
    if kind == "PickupChiefRay":
        return f"PPAR {column[3:]} -1 {solve.field} {solve.wave}"
    if column == "radius":
        arg = solve.reference if kind in ("SurfacePickup", "CocentricSurface", "CocentricRadius") else solve.value
        scale = solve.scale if kind == "SurfacePickup" else 0
        return f'{RADIUS.index(kind)} {arg:.17g} {scale:.17g} {solve.source} ""'
    if column == "material":
        return f"2 {solve.reference} 1 0 0 0 0 0 0 0"
    if column == "semi_diameter":
        return f'2 {solve.reference} {solve.source} {solve.scale:.17g} ""' if kind == "SurfacePickup" else '3 0 0 1 ""'
    if kind == "SurfacePickup":
        params = f"{solve.reference} {solve.scale:.17g}"
        if column == "conic":
            return f"PKUP {params} {solve.source}"
        prefix = "PZUP" if column == "thickness" else f"PPAR {int(column[3:])}"
        return f"{prefix} {params} {solve.offset:.17g} {solve.source}"
    key = next(k for k, v in THICKNESS.items() if v == kind)
    if key in ("TOLE", "TCOM", "TCOC"):
        return f"{key} {solve.reference} {solve.value:.17g}"
    return f"{key} {solve.value:.17g} {solve.zone:.17g}"


SPEC_TYPES = {
    "marginal_ray_angle": ("radius", "MarginalRayAngle", {"angle": "value"}),
    "chief_ray_angle": ("radius", "ChiefRayAngle", {"angle": "value"}),
    "marginal_ray_normal": ("radius", "MarginalRayNormal", {}),
    "chief_ray_normal": ("radius", "ChiefRayNormal", {}),
    "aplanatic": ("radius", "Aplanatic", {}),
    "element_power": ("radius", "ElementPower", {"power": "value"}),
    "concentric_with_surface": ("radius", "CocentricSurface", {"surface": "reference"}),
    "concentric_with_radius": ("radius", "CocentricRadius", {"surface": "reference"}),
    "f_number": ("radius", "FNumber", {"value": "value"}),
    "marginal_ray_height": ("thickness", "MarginalRayHeight", {"height": "value", "zone": "zone"}),
    "chief_ray_height": ("thickness", "ChiefRayHeight", {"height": "value"}),
    "edge_thickness": ("thickness", "EdgeThickness", {"thickness": "value", "radial_height": "zone"}),
    "optical_path_difference": ("thickness", "OpticalPathDifference", {"opd": "value", "zone": "zone"}),
    "position": ("thickness", "Position", {"surface": "reference", "length": "value"}),
    "compensator": ("thickness", "Compensator", {"surface": "reference", "sum": "value"}),
    "center_of_curvature": ("thickness", "CenterOfCurvature", {"surface": "reference"}),
    "pupil_position": ("thickness", "PupilPosition", {}),
    "maximum": ("semi_diameter", "Maximum", {}),
}


_KNOWN = frozenset({entry[1] for entry in SPEC_TYPES.values()} | {"SurfacePickup", "PickupChiefRay"})


def recompute_issue(lens, index, solve):
    """返回这一求解在当前坐标系不能重算的原因。"""
    kind = solve.kind
    if kind not in _KNOWN:
        return f"unknown solve {kind}"
    if kind == "PickupChiefRay":
        if lens.surface(index).type != "COORDBRK":
            return "chief ray parameter solve requires a coordinate break"
        if lens.ray_aiming and any(s.is_stop and s.index > index for s in lens.surfaces):
            return "chief ray parameter solve with aiming requires the stop at or before the coordinate break"
        if not (1 <= solve.field <= len(lens.fields) and 0 <= solve.wave <= len(lens.active_wavelengths)):
            return "chief ray parameter solve field or wavelength out of range"
        return None
    if kind in ("SurfacePickup", "Compensator", "Maximum"):
        return None
    ref = solve.reference
    if kind == "Position":
        if ref == index:
            return None
        first, last = (ref, index + 1) if ref < index else (index, ref)
    elif kind in ("CocentricRadius", "CocentricSurface", "CenterOfCurvature"):
        first, last = ref, index + int(kind == "CenterOfCurvature")
    elif kind in ("EdgeThickness", "ElementPower"):
        first, last = (index, index + 1) if kind == "EdgeThickness" else (index - 1, index)
    else:
        if any(s.has_pose for s in lens.surfaces):
            return "ray-based solve on a tilted or decentered system is not reconciled"
        return None
    for i in range(max(0, first), min(last, len(lens.surfaces) - 1)):
        a, b = lens.surfaces[i:i + 2]
        if a.after is not None or a.reverse_after or b.before is not None or b.type == "COORDBRK":
            return "solve requires the affected surfaces to share a coordinate system"
    return None


def from_spec(col, spec):
    kind = spec.get("type")
    if kind == "pickup_chief_ray":
        if col not in ("par1", "par2", "par3", "par4") or set(spec) - {"type", "field", "wave"}:
            raise ValueError("pickup_chief_ray requires par1–par4, a field number and an optional wavelength number")
        return Solve("PickupChiefRay", field=_index(spec.get("field", 1)), wave=_index(spec.get("wave", 0)))
    if kind == "pickup":
        if not (col in COLUMNS or col.startswith("par") and col[3:].isdigit()):
            raise ValueError(f"invalid pickup column {col}")
        if not {"surface", "type"} <= spec.keys() or set(spec) - {"surface", "type", "scale", "offset", "column"}:
            raise ValueError("pickup requires a source surface and optional scale, offset and column")
        if col == "material" and set(spec) - {"surface", "type"}:
            raise ValueError("material pickup takes only a source surface")
        source = spec.get("column", col)
        codes = {v: k for k, v in COLUMN_CODES.items()}
        code = 0 if source == col else codes[source]
        solve = Solve("SurfacePickup", reference=_index(spec["surface"]), source=code, scale=float(spec.get("scale", 1)),
                      offset=float(spec.get("offset", 0)) if col == "thickness" or col.startswith("par") else 0.0)
    else:
        if kind not in SPEC_TYPES:
            raise NotImplementedError(f"{col} solve {kind}")
        dest, name, fields = SPEC_TYPES[kind]
        if dest != col or set(spec) - {"type", *fields}:
            raise ValueError(f"{kind} requires column {dest} with parameters {list(fields)}")
        values = {}
        for key, attr in fields.items():
            if key not in spec and key not in ("height", "zone", "radial_height"):
                raise ValueError(f"{kind} requires {key}")
            raw = spec.get(key, 0)
            values[attr] = _index(raw) if attr == "reference" else float(raw)
        solve = Solve(name, **values)
    if not all(math.isfinite(v) for v in (solve.scale, solve.offset, solve.value, solve.zone)):
        raise ValueError("solve parameters must be finite")
    return solve


def _pickup(lens, config, index, col, solve):
    source = COLUMN_CODES.get(solve.source) if solve.source else col
    if source is None or solve.reference > index or (solve.reference == index and column_order(source) >= column_order(col)):
        raise ValueError(f"surface {index} {col}: pickup must reference a preceding cell")
    s = lens.surface(solve.reference)
    if col == "material":
        return s.material
    if source == "thickness":
        value = lens.thickness(s.index, config)
    elif source.startswith("par"):
        value = s.params.get(int(source[3:]), 0.0)
    else:
        value = getattr(s, "curvature" if source == "radius" and col == "radius" else source)
    return solve.offset + solve.scale * value


def _chief_ray_targets(system, index):
    from .system import OpticalSystem

    by_ray = {}
    systems = {system.lens.primary_wave: system}
    for col, solve in system.lens.surface(index).solves.items():
        if solve.kind != "PickupChiefRay":
            continue
        wave = solve.wave or system.lens.primary_wave
        if wave not in systems:
            systems[wave] = OpticalSystem(system.lens, system.lens.active_wavelengths[wave - 1][0], config=system.config,
                                          aim_scale=system.aim_scale, glasses=system.glasses, media=system._media,
                                          primary=system, allow_unverified=system.allow_unverified)
        by_ray.setdefault((solve.field, wave), []).append(int(col[3:]) - 1)
    for (field, wave), axes in by_ray.items():
        traced = systems[wave]
        x, y, _ = traced.lens.fields[field - 1]
        sx, sy = traced._field_scale()
        yield traced, x / (sx or 1.), y / (sy or 1.), axes


def _chief_ray_parameter(system, index, col):
    import numpy as np
    from scipy.optimize import least_squares

    from . import geometry
    from .trace import trace
    from .zmx import TiltDecenter

    surface = system.lens.surface(index)
    initial = np.array([surface.params.get(i, 0.) for i in range(1, 6)])
    order = int(surface.params.get(6, 0) != 0)
    pose = geometry.transform(TiltDecenter(*initial, order))
    controls, origins, directions = [], [], []
    for traced, hx, hy, axes in _chief_ray_targets(system, index):
        block = trace(traced, 0., 0., hx, hy)
        if 0 < abs(block.error[0]) <= index:
            raise ValueError("chief ray did not reach the coordinate break")
        ray = block.at(index)
        point, direction = (np.array([ray[k][0] for k in keys]) for keys in ("xyz", "lmn"))
        if not np.isfinite(point).all() or not np.isfinite(direction).all():
            raise ValueError("chief ray did not reach the coordinate break")
        controls.extend(axes)
        origins.extend([pose[:3, :3] @ point + pose[:3, 3]] * len(axes))
        directions.extend([pose[:3, :3] @ direction] * len(axes))
    origins, directions = np.asarray(origins), np.asarray(directions)

    def equations(values):
        params = initial.astype(values.dtype)
        params[controls] = values
        frame = geometry.transform(TiltDecenter(*params, order))
        points = (origins - frame[:3, 3]) @ frame[:3, :3]
        slopes = directions @ frame[:3, :3]
        return np.asarray([points[i, axis] - points[i, 2] * slopes[i, axis] / slopes[i, 2] if axis < 2
                           else slopes[i, 3 - axis] for i, axis in enumerate(controls)])

    fit = least_squares(equations, initial[controls], jac="cs", gtol=1e-15, xtol=1e-15, ftol=1e-15, max_nfev=60)
    if not fit.success or max(abs(fit.fun)) > 1e-11:
        raise ValueError("chief ray parameter solve did not converge")
    return float(fit.x[controls.index(int(col[3:]) - 1)])


def chief_ray_parameter_derivatives(system, index, variables):
    """对局部交点、方向余弦的联立零点作隐式微分，返回各求解参数对给定变量的导数。"""
    import numpy as np

    from . import adtrace

    k = next(k for k, it in enumerate(system.items) if it.index == index)
    targets = list(_chief_ray_targets(system, index))
    controls = [axis for _, _, _, axes in targets for axis in axes]
    extra = [adtrace.Variable(k, "param", axis + 1) for axis in controls]
    if any(v in variables for v in extra):
        raise ValueError("a chief ray solve cannot also be an independent variable")
    derivatives = []
    for traced, hx, hy, axes in targets:
        at = adtrace.trace_at(traced, 0., 0., [*variables, *extra], hx, hy, surfaces=[index]).at(index)
        derivatives.extend(at["xyml"[axis]].d[:, 0] for axis in axes)
    jacobian = np.asarray(derivatives)
    n = len(variables)
    try:
        implicit = np.linalg.solve(jacobian[:, n:], -jacobian[:, :n])
    except np.linalg.LinAlgError as exc:
        raise NotImplementedError("chief ray parameter derivatives require independent solve equations") from exc
    return {f"par{axis + 1}": row for axis, row in zip(controls, implicit, strict=True)}


def _height(system, k, solve):
    from .seidel import paraxial
    from .trace import trace

    if solve.kind == "MarginalRayHeight" and solve.zone:
        if abs(solve.zone) > 1:
            raise ValueError("pupil zone must be between -1 and 1")
        ray = trace(system, 0.0, solve.zone)
        y, z, m, n = (a[0, k] for a in (ray.y, ray.z, ray.m, ray.n))
        return z + (solve.value - y) * n / m
    row = paraxial(system)[int(solve.kind == "ChiefRayHeight")][k]
    return (solve.value - row[0]) / row[2]


def _curvature(system, k, solve, chief_steps):
    from .seidel import paraxial

    n1, n2 = system.n_before(k), system.items[k].n_after
    kind = solve.kind
    if kind == "ElementPower":
        if k == 0:
            raise ValueError("element power requires two surfaces")
        previous = system.items[k - 1]
        phi = (n1 - system.n_before(k - 1)) * previous.shape.vertex_curvature("y")
        return (solve.value - phi) / ((n2 - n1) * (1 - previous.thickness * phi / n1))
    h, u, _ = paraxial(system)[int(kind.startswith("Chief"))][k]
    if kind.endswith("Normal"):
        return -u / h
    if kind == "Aplanatic":
        return -u / h * (1 + n2 / n1)
    angle = -0.5 / solve.value if kind == "FNumber" else solve.value
    if not h:
        return system.items[k].surface.curvature
    if kind in ("MarginalRayAngle", "FNumber"):
        angle *= math.copysign(1.0, n2)
        curvature = (n1 * u - n2 * angle) / ((n2 - n1) * h)
        # OpticStudio 的边缘角与 F 数从零曲率修正十次；出射介质非空气时留下可测的余差。
        return curvature * (1 - (1 - 1 / abs(n2)) ** 10)
    if n2 < 0:
        raise NotImplementedError("chief ray angle solve diverges in a negative-index propagation space")
    curvature = system.items[k].surface.curvature
    if not chief_steps:
        return curvature
    target = (n1 * u - n2 * angle) / ((n2 - n1) * h)
    return target + (curvature - target) * (1 - 1 / n2) ** chief_steps


def evaluate(lens, config, index, col, solve, optical_system, *, chief_steps=10):
    """求解一个单元格；仅需要追迹的类型才构造光学系统。半径列返回曲率。"""
    kind = solve.kind
    if kind == "SurfacePickup":
        return _pickup(lens, config, index, col, solve)
    ref = solve.reference
    if kind in ("CocentricSurface", "CocentricRadius", "Position", "Compensator", "CenterOfCurvature"):
        if ref < 0 or ref >= len(lens.surfaces) or (kind != "Position" and ref > index):
            raise ValueError(f"invalid reference surface {ref}")
        if kind == "Compensator":
            return solve.value - lens.thickness(ref, config)
        if kind == "Position" and ref > index:
            return solve.value - sum(lens.thickness(i, config) for i in range(index + 1, ref))
        distance = sum(lens.thickness(i, config) for i in range(ref, index))
        if kind == "Position":
            return solve.value - distance
        radius = -distance if kind == "CocentricSurface" else lens.surface(ref).radius - distance
        if kind == "CenterOfCurvature":
            return radius
        return 0.0 if radius == 0 else 1.0 / radius
    system = optical_system()
    if kind == "PickupChiefRay":
        return _chief_ray_parameter(system, index, col)
    k = next(i for i, item in enumerate(system.items) if item.index == index)
    if kind in ("MarginalRayHeight", "ChiefRayHeight"):
        return _height(system, k, solve)
    if col == "radius" and kind in RADIUS:
        return _curvature(system, k, solve, chief_steps)
    if kind == "PupilPosition":
        return _pupil_position(system, k)
    if kind == "OpticalPathDifference":
        return _opd_thickness(system, index, solve)
    if kind == "EdgeThickness":
        radius = solve.zone or lens.surface(index).semi_diameter
        s1, s2 = (it.shape.sag(0.0, radius)[0] for it in system.items[k:k + 2])
        return float(s1 - s2 + solve.value)
    raise NotImplementedError(f"surface {index} {col}: {kind}")


def apply(surface, column, value):
    if column == "material":
        surface.material = value
        return
    if not math.isfinite(value):
        raise ValueError(f"surface {surface.index} {column}: solve has no finite solution")
    if column.startswith("par"):
        n = int(column[3:])
        surface.params[n] = value
        if n > 12:
            surface.extra[n - 12] = value
    else:
        setattr(surface, "curvature" if column == "radius" else column, value)


def _opd_thickness(system, index, solve):
    import numpy as np
    from scipy.optimize import root_scalar

    from .psf import opd_from_trace
    from .system import OpticalSystem
    from .trace import trace

    if solve.zone == 0:
        raise NotImplementedError("zero-zone OPD compares the chief ray to itself and cannot determine a thickness")
    if abs(solve.zone) > 1:
        raise ValueError("OPD solve requires a pupil zone between -1 and 1")
    lens = copy.deepcopy(system.lens)
    surface = lens.surface(index)

    def residual(thickness):
        surface.thickness = thickness
        trial = OpticalSystem(lens, wavelength_um=system.wavelength, config=system.config,
                              glasses=system.glasses, media=system._media, allow_unverified=system.allow_unverified)
        block = trace(trial, [0, 0], [0, solve.zone])
        # OpticStudio 的厚度解使用完整光路，中央遮挡不会去掉参考主光线。
        opd, ok = opd_from_trace(trial, replace(block, vig=np.zeros_like(block.vig)), experimental=True)
        if not ok[1]:
            raise ValueError("OPD solve cannot trace its reference and pupil rays")
        return float(opd[1]) / (system.wavelength * 1e-3) - solve.value

    t = surface.thickness
    if abs(residual(t)) < 1e-10:
        return t
    root = root_scalar(residual, method="secant", x0=t, x1=t + max(1e-4, abs(t) * 1e-4), xtol=1e-10, maxiter=40)
    if not root.converged or abs(residual(root.root)) > 1e-6:
        raise ValueError("OPD thickness solve did not converge")
    return root.root


def _pupil_position(system, k):
    from .trace import trace

    if system.lens.field_type not in ("ANGLE", "OP1"):
        raise NotImplementedError("pupil position solve requires angular or object-height fields")
    scale = system._field_scale()[1]
    if not scale:
        system = copy.copy(system)
        system.lens = replace(system.lens, fields=[(0., 1., 1.)])
        scale = 1.
    ray = trace(system, 0, 0, 0, 0.01 / scale)
    return ray.z[0, k] - ray.y[0, k] * ray.n[0, k] / ray.m[0, k]
