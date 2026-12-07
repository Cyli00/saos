from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .system import OpticalSystem, paraxial_rays

COLUMNS = ("S1", "S2", "S3", "S4", "S5", "CL", "CT")
WAVES = {"W040": ("S1", 8.0), "W131": ("S2", 2.0), "W222": ("S3", 2.0), "W220P": ("S4", 4.0), "W311": ("S5", 2.0),
         "W020": ("CL", 2.0), "W111": ("CT", 1.0)}
SUPPORTED = ("STANDARD", "EVENASPH")


@dataclass
class Seidel:

    surfaces: list[int]
    rows: np.ndarray
    wavelength: float
    invariant: float
    marginal: list[tuple]
    chief: list[tuple]

    def totals(self) -> np.ndarray:
        return self.rows.sum(axis=0)

    def waves(self) -> dict[str, np.ndarray]:
        lam = self.wavelength * 1e-3
        return {name: self.rows[:, COLUMNS.index(column)] / (divisor * lam) for name, (column, divisor) in WAVES.items()}


def _check(system: OpticalSystem) -> None:
    if system.has_pose:
        raise NotImplementedError("Seidel sums require a centred optical system")
    bad = [f"{it.index} ({'mirror' if it.reflect else it.shape.kind})" for it in system.items[:-1]
           if it.reflect or it.shape.kind not in SUPPORTED]
    if bad:
        raise NotImplementedError(f"第 {', '.join(bad)} 面：三阶像差只做同轴的 Standard 与 Even Asphere 折射面")


def max_field(system: OpticalSystem) -> float:
    return max((float(np.hypot(x, y)) for x, y, _ in system.lens.fields), default=0.0)


def launch(system: OpticalSystem, hy: float = 1.0) -> tuple[tuple[float, float], tuple[float, float]]:
    z_ep, radius = system.pupil_reference()
    if not np.isfinite(z_ep):
        raise NotImplementedError("入瞳在无穷远（物方远心）：近轴主光线没有按视场角的定义")
    field = max_field(system) * float(hy)
    if not system.finite_object:
        if system.lens.field_type != "ANGLE":
            raise NotImplementedError("无穷远物体的三阶像差只支持角度视场")
        slope = float(np.tan(np.radians(field)))
        return (float(radius), 0.0), (-slope * z_ep, slope)
    span = z_ep + system.object_thickness
    if abs(span) < 1e-12:
        raise NotImplementedError("物面与入瞳重合：近轴光线没有定义")
    u = float(radius) / span
    if system.lens.field_type == "OP1":
        height = field
    elif system.lens.field_type == "ANGLE":
        height = -float(np.tan(np.radians(field))) * span
    else:
        raise NotImplementedError(f"视场类型 {system.lens.field_type} 未实现（三阶像差只支持角度与物高视场）")
    ubar = -height / span
    return (u * system.object_thickness, u), (height + ubar * system.object_thickness, ubar)


def paraxial(system: OpticalSystem, hy: float = 1.0) -> tuple[list[tuple], list[tuple]]:
    (h, u), (hbar, ubar) = launch(system, hy)
    return paraxial_rays(system.items, h, u, system.n_before(0)), paraxial_rays(system.items, hbar, ubar, system.n_before(0))


def _quartic_departure(it) -> float:
    surface = it.surface
    c0 = float(surface.curvature)
    cv = float(it.shape.vertex_curvature("y"))
    alpha2 = float(surface.params.get(2, 0.0)) if it.shape.kind == "EVENASPH" else 0.0
    return (1.0 + float(surface.conic)) * c0 ** 3 / 8.0 + alpha2 - cv ** 3 / 8.0


def seidel(system: OpticalSystem, short: OpticalSystem | None = None, long: OpticalSystem | None = None) -> Seidel:
    _check(system)
    marginal, chief = paraxial(system)
    n0 = system.n_before(0)
    invariant = n0 * (marginal[0][1] * chief[0][0] - chief[0][1] * marginal[0][0])
    rows, surfaces = [], []
    for k, it in enumerate(system.items[:-1]):
        n1, n2 = system.n_before(k), it.n_after
        c = float(it.shape.vertex_curvature("y"))
        h, u, ua = marginal[k]
        hb, ub, uba = chief[k]
        a, ab = n1 * (h * c + u), n1 * (hb * c + ub)
        d_un, d_ubn, d_n = ua / n2 - u / n1, uba / n2 - ub / n1, 1.0 / n2 - 1.0 / n1
        s1 = -a * a * h * d_un
        s2 = -a * ab * h * d_un
        s3 = -ab * ab * h * d_un
        s4 = -invariant * invariant * c * d_n
        s5 = -ab * ab * hb * d_un + ab * invariant * d_ubn
        asphere = 8.0 * _quartic_departure(it) * (n2 - n1)
        s1 += asphere * h ** 4
        s2 += asphere * h ** 3 * hb
        s3 += asphere * h ** 2 * hb ** 2
        s5 += asphere * h * hb ** 3
        cl = ct = 0.0
        if short is not None and long is not None:
            d1 = short.n_before(k) - long.n_before(k)
            d2 = short.items[k].n_after - long.items[k].n_after
            d_dn = d2 / n2 - d1 / n1
            cl, ct = a * h * d_dn, ab * h * d_dn
        rows.append((s1, s2, s3, s4, s5, cl, ct))
        surfaces.append(it.index)
    return Seidel(surfaces, np.asarray(rows, dtype=float).reshape(len(rows), len(COLUMNS)), float(system.wavelength),
                  float(invariant), marginal, chief)
