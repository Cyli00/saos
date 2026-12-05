"""优化雅可比：给 rtc.kernel 的单步播下设计变量的切向种子，一次追迹得到全部变量列。

求交按隐函数定理 ``dt/dθ = −F_θ/F_t``，Newton 迭代本身不展开。发射对变量的依赖分三类：

- 入瞳位置和半径：由光瞳的近轴量给出（``_pupil``）；
- 有限物距的发射方向：朝向随变量移动的入瞳；
- 实际瞄准：发射量 a 由 ``G(a, θ) = stop(a, θ) − target(θ) = 0`` 决定，``da/dθ = −J⁻¹·(∂stop/∂θ − ∂target/∂θ)``。
  a 多占两个切向分量一起走完，到终点再线性组合，不用追两遍。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, replace

import numpy as np

from . import dual as D
from . import geometry, kernel
from .system import OpticalSystem, conjugate_power, fno_pupil_radius, na_pupil_radius, paraxial_rays, stop_transfer
from .zmx import TILT_FIELDS, TiltDecenter
from .trace import aim_by_position, cone_direction, launched, lens_phase


@dataclass(frozen=True)
class Variable:
    """一个面上的连续设计变量。``param`` 取 Par 列号；``before/after`` 的列号 1–5
    分别是 dx、dy、tx、ty、tz（mm、度）。grid 为从左上起按行编号的格点值，首点下标为零。逆变换随面前变量一起变化。"""

    item: int        # OpticalSystem.items 的下标（不是 .zmx 的面号）
    field: str       # 曲率、圆锥、厚度、参数或光阑半口径
    param: int = 0   # field == "param" 时的参数号

    def key(self):
        return (self.item, self.field, self.param)

    def value(self, system: OpticalSystem) -> float:
        it = system.items[self.item]
        if self.field in ("nd","vd"):
            return getattr(it.surface.material, self.field)
        if self.field in ("nd_offset", "vd_offset"):
            from .material.types import Catalog
            if not isinstance(it.surface.material, Catalog):
                raise ValueError("index offsets require catalog glass")
            return getattr(it.surface.material, self.field, 0.)
        if self.field == "thickness":
            return float(it.thickness)
        if self.field == "semi_diameter":
            return float(it.semi)
        if self.field in ("before", "after"):
            if self.param not in range(1, 6):
                raise ValueError("tilt/decenter parameter must be between 1 and 5")
            spec = getattr(it.surface, self.field)
            return spec.values()[self.param - 1] if spec else 0.0
        if self.field == "grid":
            grid = it.surface.grid
            if grid is None or not 0 <= self.param < grid.nx * grid.ny:
                raise ValueError("grid node index is outside the surface")
            return float(grid.nodes.reshape(-1, 5)[self.param, 0])
        if self.field == "param":
            return float(it.surface.params.get(self.param, 0.0))
        return float(getattr(it.surface, self.field))

    def label(self, system: OpticalSystem | None = None) -> str:
        surf = system.items[self.item].index if system is not None else self.item
        if self.field == "param":
            return f"面{surf}.参数{self.param}"
        if self.field in ("before", "after"):
            return f"面{surf}.{self.field}.{TILT_FIELDS[self.param - 1]}"
        if self.field == "semi_diameter":
            return f"面{surf}.半口径"
        if self.field in ("nd_offset", "vd_offset"):
            return f"面{surf}.{'折射率偏差' if self.field == 'nd_offset' else '阿贝数偏差'}"
        return f"面{surf}.{'曲率' if self.field == 'curvature' else '圆锥' if self.field == 'conic' else '厚度'}"


def variables_from_lens(system: OpticalSystem) -> list[Variable]:
    """从 ``.zmx`` 的变量标志读出变量表（``CURV`` 第 2 列 = 1、``DISZ`` 第 2 列 = 1、``VPAR n``）。"""
    out: list[Variable] = []
    for k, it in enumerate(system.items):
        s = it.surface
        if getattr(s, "solve_radius", 0) == 1:
            out.append(Variable(k, "curvature"))
        if getattr(s, "solve_thickness", 0) == 1:
            out.append(Variable(k, "thickness"))
        out.extend(Variable(k, "grid", n) for n in sorted(s.variable_grid))
        if s.semi_variable:
            out.append(Variable(k, "semi_diameter"))
        for p in sorted(s.variable_params):
            out.append(Variable(k, "param", p))
    return out


def system_with_variables(system: OpticalSystem, variables: list[Variable], theta) -> OpticalSystem:
    """把变量写入独立的镜头与 items，供求交值、差分和优化终点共同使用。"""
    theta = np.asarray(theta, dtype=float)
    if theta.shape != (len(variables),) or not np.all(np.isfinite(theta)):
        raise ValueError("变量值须为与变量表等长的一维有限数组")
    if len({v.key() for v in variables}) != len(variables):
        raise ValueError("变量表不能重复同一个参数")
    if not variables:
        return system
    lens = copy.deepcopy(system.lens)
    for it in system.items:
        surface = copy.deepcopy(it.surface)
        surface.thickness, surface.semi_diameter = it.thickness, it.semi
        lens.surfaces[lens.surfaces.index(lens.surface(it.index))] = surface
    for v, value in zip(variables, theta):
        if not 0 <= v.item < len(system.items):
            raise ValueError(f"变量面下标越界：{v.item}")
        s = lens.surface(system.items[v.item].index)
        if v.field == "param":
            if s.type == "COORDBRK" and v.param not in range(1, 6):
                raise ValueError("only coordinate break parameters 1–5 are continuous")
            s.params[v.param] = float(value)
        elif v.field == "grid":
            if s.grid is None or not 0 <= v.param < s.grid.nx * s.grid.ny:
                raise ValueError("grid node index is outside the surface")
            s.grid.nodes.reshape(-1, 5)[v.param, 0] = value
        elif v.field in ("before", "after"):
            if v.param not in range(1, 6) or (v.field == "after" and s.reverse_after) or s.type == "COORDBRK":
                raise ValueError("only explicit surface tilt/decenter parameters 1–5 can vary")
            spec = getattr(s, v.field) or TiltDecenter()
            setattr(s, v.field, replace(spec, **{TILT_FIELDS[v.param - 1]: float(value)}))
        elif v.field in ("nd_offset", "vd_offset"):
            from .material.types import Catalog, CatalogOffset
            if not isinstance(s.material, Catalog):
                raise ValueError("index offsets require catalog glass")
            if not isinstance(s.material, CatalogOffset):
                band = all(.3 <= w <= 2.5 for w, _ in lens.active_wavelengths)
                s.material = CatalogOffset(s.material.name, 0., 0., band)
            s.material = replace(s.material, **{v.field: float(value)})
        elif v.field in ("nd", "vd"):
            from .material.types import Model
            if not isinstance(s.material, Model):
                raise ValueError("index and Abbe variables require model glass")
            s.material = replace(s.material, **{v.field:float(value)})
        elif v.field in ("curvature", "conic", "thickness", "semi_diameter"):
            if v.field == "semi_diameter":
                if lens.aperture_type != "FLOA" or not s.is_stop or value <= 0:
                    raise ValueError("半口径变量仅用于 Float By Stop Size 的光阑，且必须大于零")
                if s.aperture_code == 10:
                    s.ap_max = float(value)
            setattr(s, v.field, float(value))
        else:
            raise ValueError(f"未知变量字段：{v.field}")
    for row in lens.mce:
        if row.op == "THIC" and row.config == system.config:
            row.value = lens.surface(row.surface).thickness
    return OpticalSystem(lens, wavelength_um=system.wavelength, config=system.config,
                         aim_scale=system.aim_scale, glasses=system.glasses, media=system._media,
                         allow_unverified=system.allow_unverified, sag_normals=system.sag_normals,
                         grin_integration=system.grin_integration)


def thickness_sensitivity(system: OpticalSystem, variables: list[Variable], theta) -> np.ndarray:
    """各面厚度对变量的导数，形状 (面数, 变量数)。多重结构的 pickup 让一个面的厚度跟着另一个面走，
    所以不一定是对角阵；厚度对变量线性，变量加 1 后重建系统读差值就是精确导数。"""
    out = np.zeros((len(system.items), len(variables)))
    thickness = [j for j, v in enumerate(variables) if v.field == "thickness"]
    if not any(row.pickup for row in system.lens.mce):
        for j in thickness:
            out[variables[j].item, j] = 1.0
        return out
    base = np.array([it.thickness for it in system.items], dtype=float)
    for j in thickness:
        probe = np.array(theta, dtype=float)
        probe[j] += 1.0
        changed = system_with_variables(system, variables, probe)
        with np.errstate(invalid="ignore"):
            out[:, j] = np.nan_to_num(np.array([it.thickness for it in changed.items], dtype=float) - base)
    return out


class _GradientTangents(geometry.Gradient):
    """以同一个介质剖面和近轴探针传播入口折射率与传递矩阵的切向。"""

    def __init__(self, surface, item, variables, k):
        from .grin_paraxial import paraxial_profile

        super().__init__(surface)
        self.profile = item.shape.profile
        self.seeds = np.tile(self.profile, (len(variables), 1)).astype(complex)
        for j, var in enumerate(variables):
            if var.item == k:
                for col, scale in item.shape.links(var.field, var.param):
                    if col < 0:
                        self.seeds[j, -col] += 1e-24j*scale
        self.paraxial_seeds = [paraxial_profile(row) for row in self.seeds]

    @staticmethod
    def _seed(value, j):
        if isinstance(value, D.Dual):
            return value.v+1e-24j*(value.d[j] if len(value.d) else 0.)
        return value+0j

    def paraxial_index(self, x, y, z):
        from .grin import interface_index

        coords = (x, y, z)
        value = super().paraxial_index(*(float(getattr(v, "v", v)) for v in coords))
        deriv = [interface_index(row, *(complex(self._seed(v, j)) for v in coords)).imag*1e24
                 for j, row in enumerate(self.paraxial_seeds)]
        return D.Dual(value, np.asarray(deriv))

    def paraxial_matrix(self, thickness, axis):
        from .grin_paraxial import transfer

        values = super().paraxial_matrix(float(getattr(thickness, "v", thickness)), axis)
        derivatives = np.array([np.imag(transfer(row, self._seed(thickness, j), axis))*1e24
                                for j, row in enumerate(self.paraxial_seeds)]).reshape(-1, 4)
        return tuple(D.Dual(v, derivatives[:, i]) for i, v in enumerate(values))


def index_derivatives(system, variables):
    """面后有符号折射率的导数；反射与坐标断点沿用入射介质。"""
    from .material.model import dispersion

    result = np.zeros((len(system.items),len(variables)))
    for j,v in enumerate(variables):
        if v.field not in ("nd", "vd", "nd_offset", "vd_offset"):
            continue
        it = system.items[v.item]
        spec = it.surface.material
        if v.field.endswith("_offset"):
            glass = it.medium.glass
            dispersive = getattr(spec, "dispersive", all(.3 <= w <= 2.5 for w, _ in system.lens.active_wavelengths))
            slope = float(v.field == "nd_offset")
            if dispersive and glass.vd:
                nd = glass.nd + getattr(spec, "nd_offset", 0.)
                vd = glass.vd + getattr(spec, "vd_offset", 0.)
                if vd > 0:
                    slope = dispersion(system.wavelength, nd + 1e-30j * (v.field == "nd_offset"),
                                       vd + 1e-30j * (v.field == "vd_offset"), glass.dpgf).imag / 1e-30
            relative = slope / abs(it.n_after)
        elif spec.vd <= 0:
            relative = float(v.field == "nd")/spec.nd
        else:
            value = dispersion(system.wavelength, spec.nd + (1e-30j if v.field == "nd" else 0.),
                              spec.vd + (1e-30j if v.field == "vd" else 0.), spec.dpgf)
            relative = value.imag/(1e-30*value.real)
        for k in range(v.item,len(system.items)):
            after = system.items[k]
            if k != v.item and not after.reflect and after.type != "COORDBRK":
                break
            result[k,j] = after.n_after*relative
    return result


def _dual_items(system: OpticalSystem, variables: list[Variable], theta, thickness: np.ndarray):
    """面属性换成 Dual 的 items，只给近轴追迹和理想透镜相位用；原件不动。"""
    p = len(variables)
    indices = index_derivatives(system, variables)
    tang = {v.key(): D.Dual.param(float(theta[i]), i, p) for i, v in enumerate(variables)}
    items = []
    for k, it in enumerate(system.items):
        surf = copy.copy(it.surface)
        surf.params = dict(it.surface.params)
        surf.curvature = tang.get((k, "curvature", 0), surf.curvature)
        surf.conic = tang.get((k, "conic", 0), surf.conic)
        surf.semi_diameter = tang.get((k, "semi_diameter", 0), surf.semi_diameter)
        for (i, field, pa), val in tang.items():
            if i == k and field == "param":
                surf.params[pa] = val
        thick = D.Dual(np.asarray(it.thickness, dtype=np.float64), thickness[k].copy()) if thickness[k].any() else it.thickness
        focal = surf.params.get(1, it.focal) if it.type == "PARAXIAL" and it.focal is not None else it.focal
        shape = geometry.make(surf)
        if it.type == "GRID_SAG":
            local = [(field, pa, val) for (i, field, pa), val in tang.items() if i == k]
            shape = geometry.GridSag(it.surface, local)
        if isinstance(shape, geometry.Gradient):
            shape = _GradientTangents(surf, it, variables, k)
            from .grin import interface_index

            dn = np.array([interface_index(seed, 0j, 0j, 0j).imag*1e24 for seed in shape.seeds])
            indices[k] += it.sign*dn
        if it.type == "ZONEPLAT":
            shape.media = it.shape.media
        shape.sag_normals = it.shape.sag_normals
        items.append(replace(it, surface=surf, shape=shape, thickness=thick, focal=focal,
                             n_after=D.Dual(np.asarray(it.n_after),indices[k]) if np.any(indices[k]) else it.n_after,
                             semi=tang.get((k, "semi_diameter", 0), it.semi)))
    return items


class ADBlock:
    """AD 追迹结果：``at(面号)`` 返回各量的 ``Dual``，切向轴长 = 变量个数。"""

    def __init__(self, out, tangents, slot, error, vig, phases, surface_index: list[int]):
        self.out, self.tangents, self.slot, self.error, self.vig = out, tangents, slot, error, vig
        self.phases = phases
        self.surface_index = surface_index

    def at(self, surf: int) -> dict:
        k = self.surface_index.index(surf)
        place = self.slot[k]
        if place < 0:
            raise KeyError(f"第 {surf} 面的切向没有记录，用 surfaces 参数要求它")
        names = ("x", "y", "z", "l", "m", "n", "opl")
        result = {name: D.Dual(self.out[:, k, c], np.moveaxis(self.tangents[:, place, :, c], 0, 1)) for c, name in enumerate(names)}
        result["phase"] = self.phases[k]
        return result


def _vector(value, P: int) -> np.ndarray:
    if not isinstance(value, D.Dual) or value.d.shape[0] == 0:
        return np.zeros(P)
    return np.ravel(value.d).copy()


def _pupil(system: OpticalSystem, reference, primary: OpticalSystem, P: int):
    """入瞳半径和位置对变量的导数 (dr, dz_ep)，形状 (P,)。入瞳按主波长定（见 OpticalSystem.pupil_reference）。"""
    a, b = (D._as(v) for v in stop_transfer(reference, system.stop))
    z_ep = b / a if abs(float(np.ravel(a.v)[0])) >= 1e-12 else None
    if system.lens.telecentric_object:
        z_ep = 1e10
    r = None
    if system.lens.aperture_type == "FLOA":
        primary.stop_semi_diameter()
        if not np.isfinite(a.v) or abs(float(a.v)) < 1e-14:
            raise ValueError("光阑传递系数为零，半口径导数没有定义")
        r = reference[system.stop].semi / abs(a)
    elif system.lens.aperture_type == "FNO":
        r = fno_pupil_radius(reference, system.lens.aperture_value)
    elif system.lens.aperture_type == "OBNA" and z_ep is not None:
        r = na_pupil_radius(z_ep, system.object_thickness if system.finite_object else 0.0, system.lens.aperture_value)
    elif system.lens.aperture_type == "WFNO":
        r = 0.5 / (abs(conjugate_power(reference, system.object_thickness, z_ep)) * system.lens.aperture_value)
    elif system.lens.aperture_type == "CONE":
        r = (system.object_thickness + z_ep) * np.tan(np.deg2rad(system.lens.aperture_value))
    return _vector(r, P), _vector(z_ep, P)


def _launch_seed(system, n_ray, P, extra, qx, qy, hx, hy, dr, dz_ep, position_aim, x0, y0, z0, reference, real_slopes):
    """发射光线对变量的切向种子，形状 (光线, P + extra, 7)。瞄准解的那一部分由隐函数项补上。"""
    seed = np.zeros((n_ray, P + extra, kernel.TANGENT))
    dtx = np.zeros((n_ray, P))
    dty = np.zeros_like(dtx)
    z_ep, r = system.pupil_reference()
    if system.lens.field_type == "OP2":
        sx, sy = system._field_scale()
        ep = D.Dual(np.asarray(z_ep), dz_ep)
        for deriv, coord, axis in ((dtx, hx * sx, "x"), (dty, hy * sy, "y")):
            deriv[:] = coord[:, None] * _vector(conjugate_power(reference, system.object_thickness, ep, axis), P)
    if real_slopes is not None:
        dtx, dty = real_slopes
    if not system.finite_object:
        if system.lens.aperture_type in ("EPD", "FLOA", "FNO", "WFNO"):
            seed[:, :P, 2] = dz_ep
            if not position_aim:
                seed[:, :P, 0] = qx[:, None] * dr
                seed[:, :P, 1] = qy[:, None] * dr
        if system.lens.field_type in ("OP2", "OP3"):
            tx, ty = system.field_slopes(hx, hy)
            d = np.stack((tx, ty, np.ones_like(tx)), axis=-1)
            length = np.linalg.norm(d, axis=1)
            d /= length[:, None]
            dv = np.stack((dtx, dty, np.zeros_like(dtx)), axis=-1)
            seed[:, :P, 3:6] = (dv - d[:, None] * (d[:, None] * dv).sum(axis=2, keepdims=True)) / length[:, None, None]
        return seed
    # 有限物距：物点随入瞳移动（角度视场），发射方向指向入瞳上的 (qx·r, qy·r, z_ep)
    dxo, dyo = np.zeros((n_ray, P)), np.zeros((n_ray, P))
    if system.lens.field_type in ("ANGLE", "OP4", "OP2", "OP3"):
        tx, ty = system.field_slopes(hx, hy)
        dxo, dyo = -np.asarray(tx)[:, None] * dz_ep, -np.asarray(ty)[:, None] * dz_ep
    span = z_ep + system.object_thickness
    dxo -= span * dtx
    dyo -= span * dty
    seed[:, :P, 0], seed[:, :P, 1] = dxo, dyo
    if extra:
        return seed
    if system.lens.aperture_type == "CONE":
        tx, ty = -x0 / span, -y0 / span
        dtx, dty = -(dxo + tx[:, None] * dz_ep) / span, -(dyo + ty[:, None] * dz_ep) / span
        d = cone_direction(tx[:, None] + 1e-30j*dtx, ty[:, None] + 1e-30j*dty,
                           qx[:, None], qy[:, None], system.lens.aperture_value, system.lens.apodization == "CosineCubed")
        seed[:, :P, 3:6] = d.imag / 1e-30
        return seed
    vx, vy, vz = qx * r - x0, qy * r - y0, np.full(n_ray, z_ep) - z0
    length = np.sqrt(vx * vx + vy * vy + vz * vz)[:, None]
    dvx = qx[:, None] * dr - dxo
    dvy = qy[:, None] * dr - dyo
    dvz = np.broadcast_to(dz_ep, (n_ray, P))
    projection = (vx[:, None] * dvx + vy[:, None] * dvy + vz[:, None] * dvz) / length ** 3
    seed[:, :P, 3] = dvx / length - vx[:, None] * projection
    seed[:, :P, 4] = dvy / length - vy[:, None] * projection
    seed[:, :P, 5] = dvz / length - vz[:, None] * projection
    seed[:, :P, 3:6] *= np.sign(z_ep + system.object_thickness)
    return seed


def _seed_aim_unknowns(seed, P, position_aim, d) -> None:
    """瞄准未知量占最后两个切向分量：发射位置 (x0, y0) 或发射斜率 (ux, uy)。"""
    if position_aim:
        seed[:, P, 0] = 1.0
        seed[:, P + 1, 1] = 1.0
        return
    w = 1.0 / d[:, 2]
    ux, uy = d[:, 0] * w, d[:, 1] * w
    w3 = w * w * w
    seed[:, P, 3], seed[:, P, 4], seed[:, P, 5] = 1.0 / w - ux * ux / w3, -ux * uy / w3, -ux / w3
    seed[:, P + 1, 3], seed[:, P + 1, 4], seed[:, P + 1, 5] = -ux * uy / w3, 1.0 / w - uy * uy / w3, -uy / w3


def _image_slope_derivatives(primary, variables, thickness, links, hx, hy, dz_ep):
    """实像高固定，隐式微分主光线在像面处的两个截距。"""
    tx, ty = primary.field_slopes(hx, hy)
    zero = np.zeros_like(tx)
    d = np.column_stack((tx, ty, np.ones_like(tx)))
    d /= np.linalg.norm(d, axis=1)[:, None]
    count = len(variables)
    seed = np.zeros((len(tx), count + 2, kernel.TANGENT))
    seed[:, :count, 2] = dz_ep
    _seed_aim_unknowns(seed, count, False, d)
    packed, dvz = _tangent_system(primary, variables, thickness, 2)
    slot = np.full(len(primary.items), -1, np.int64)
    slot[-1] = 0
    _, error, _, deriv = kernel.trace(packed, zero, zero, np.full_like(tx, primary.entrance_pupil()[0]), d,
                                       kernel.Tangents(seed, dvz, *links, slot))
    if error.any():
        raise ValueError("real image height chief ray misses the image")
    jacobian = deriv[:, 0, :, :2].transpose(0, 2, 1)
    result = np.linalg.solve(jacobian[:, :, count:], -jacobian[:, :, :count])
    return result[:, 0], result[:, 1]


def _target_tangent(system, primary, reference, variables, links, thickness, dr, dz):
    """光阑半径 (Rx, Ry) 对变量的导数，形状 (P, 2)：瞄准目标是 (px·Rx, py·Ry)。"""
    P = len(variables)
    if system.aim_scale is not None:
        return np.zeros((P, 2))
    if system.lens.aperture_type == "FLOA":
        dR = _vector(reference[system.stop].semi, P)
        return np.stack([dR, dR], axis=1)
    ep, radius = primary.pupil_reference()
    if system.lens.ray_aiming == 1:
        height = D.Dual(np.asarray(radius), dr)
        slope = 0.
        if primary.finite_object:
            slope = height / D.Dual(np.asarray(primary.object_thickness + ep), dz)
            height = primary.object_thickness * slope
        radius = abs(paraxial_rays(reference, height, slope)[system.stop][0])
        return np.repeat(_vector(radius, P)[:, None], 2, axis=1)

    packed, dvz = _tangent_system(primary, variables, thickness, 0)
    slot = np.full(len(primary.items), -1, np.int64)
    slot[primary.stop] = 0
    if primary.finite_object:
        span = ep + primary.object_thickness
        slope = radius / span
        du = (dr - slope * dz) / span
        norm = np.hypot(1., slope)
        seed = np.zeros((2, P, kernel.TANGENT))
        seed[0, :, 3] = seed[1, :, 4] = du / norm**3
        seed[:, :, 5] = -slope * du / norm**3
        directions = np.array([[slope, 0., 1.], [0., slope, 1.]]) / norm
        _, _, _, tangent = kernel.trace(packed, np.zeros(2), np.zeros(2), np.full(2, -primary.object_thickness), directions,
                                        kernel.Tangents(seed, dvz, *links, slot))
        return np.column_stack((tangent[0, 0, :, 0], tangent[1, 0, :, 1]))
    seed = np.zeros((1, P, kernel.TANGENT))
    seed[0, :, 1] = dr
    out, _, _, tangent = kernel.trace(packed, [0.], [radius], [0.], [[0., 0., 1.]], kernel.Tangents(seed, dvz, *links, slot))
    dR = np.sign(out[0, primary.stop, 1]) * tangent[0, 0, :, 1]
    return np.repeat(dR[:, None], 2, axis=1)


def _links(system, variables):
    """设计变量落到面参数行的连接表，按面排好。"""
    per_surface = [[] for _ in system.items]
    for j, v in enumerate(variables):
        for col, mult in system.items[v.item].shape.links(v.field, v.param):
            per_surface[v.item].append((j, col, mult))
    indices = index_derivatives(system,variables)
    for k,j in zip(*np.nonzero(indices)):
        per_surface[k].append((j,kernel.INDEX_AFTER,indices[k,j]))
        if k+1 < len(per_surface):
            per_surface[k+1].append((j,kernel.INDEX_BEFORE,indices[k,j]))
    ptr = np.zeros(len(system.items) + 1, np.int64)
    ptr[1:] = np.cumsum([len(rows) for rows in per_surface])
    flat = [row for rows in per_surface for row in rows]
    return (ptr, np.array([r[0] for r in flat], np.int64), np.array([r[1] for r in flat], np.int64),
            np.array([r[2] for r in flat], np.float64))


def _seeded_surface(item, var):
    s = copy.copy(item.surface)
    if var.field == "param":
        s.params = dict(s.params)
        s.params[var.param] = s.params.get(var.param, 0) + 1e-30j
    elif var.field in ("before", "after"):
        spec = getattr(s, var.field) or TiltDecenter()
        field = TILT_FIELDS[var.param - 1]
        setattr(s, var.field, replace(spec, **{field: getattr(spec, field) + 1e-30j}))
    elif var.field in ("curvature", "conic"):
        setattr(s, var.field, getattr(s, var.field) + 1e-30j)
    focal = s.params.get(1) if item.type == "PARAXIAL" else None
    shape = geometry.make(s, sag_normals=item.shape.sag_normals)
    n_after = item.n_after
    if isinstance(shape, geometry.Gradient):
        from .grin import interface_index

        shape.profile = item.shape.profile.astype(complex)
        for col, scale in item.shape.links(var.field, var.param):
            if col < 0:
                shape.profile[-col] += 1e-30j*scale
        n_after = item.sign*interface_index(shape.profile, 0j, 0j, 0j)
    return replace(item, surface=s, shape=shape, n_after=n_after, focal=focal)


def _posed_pupil(primary, variables, thickness, reference):
    """在同一局部近轴传递上播种复步；对光阑 y=0 隐式求导得到 ENPP 的切向。"""
    p = len(variables)
    slope = np.tan(np.deg2rad(0.001))
    z_ep, radius = primary.pupil_reference()
    height = -z_ep * slope
    stop = primary.stop
    y_h = primary.paraxial_path((0, height + 1e-30j), (0, slope), stop)[-1][1].imag / 1e-30
    if abs(y_h) < 1e-14:
        raise ValueError("entrance pupil derivative is singular")
    dz, dr = np.zeros(p), np.zeros(p)
    distances = np.array([it.thickness for it in primary.items])
    indices = index_derivatives(primary,variables)
    for j, var in enumerate(variables):
        probe = copy.copy(primary)
        items = list(primary.items)
        items[var.item] = _seeded_surface(items[var.item], var)
        if np.any(indices[:,j]):
            items = [replace(it,n_after=it.n_after+1e-30j*dn) for it,dn in zip(items,indices[:,j])]
        poses = geometry.relative_poses(items, distances + 1e-30j * thickness[:, j])
        probe.items = [replace(it, _relative=pose) for it, pose in zip(items, poses)]
        dz[j] = probe.paraxial_path((0, height + 0j), (0, slope), stop)[-1][1].imag / (1e-30 * y_h * slope)
        if primary.lens.aperture_type == "FLOA":
            a = probe.paraxial_path((0, 1.0 + 0j), (0, 0), stop)[-1][1]
            dsemi = int(var.item == stop and var.field == "semi_diameter")
            dr[j] = dsemi / abs(a.real) - radius * a.imag / (1e-30 * a.real)
    if primary.lens.aperture_type == "FNO":
        dr = _vector(fno_pupil_radius(reference, primary.lens.aperture_value), p)
    elif primary.lens.aperture_type == "OBNA":
        dr = _vector(na_pupil_radius(D.Dual(np.array(z_ep), dz), primary.object_thickness, primary.lens.aperture_value), p)
    elif primary.lens.aperture_type == "WFNO":
        power = conjugate_power(reference, primary.object_thickness, D.Dual(np.array(z_ep), dz))
        dr = _vector(0.5 / (abs(power) * primary.lens.aperture_value), p)
    return dr, dz


def _tangent_system(system, variables, thickness, extra):
    packed = system.packed()
    if packed.poses is None:
        return packed, _vertex_tangent(thickness, extra)
    columns = len(variables) + extra
    derivatives = np.zeros((len(system.items), columns, 3, 4))
    distances = np.array([it.thickness for it in system.items])
    for j, var in enumerate(variables):
        item = system.items[var.item]
        geometric = var.field in ("before", "after") or (item.type == "COORDBRK" and var.field == "param")
        if not geometric and not thickness[:, j].any():
            continue
        items = list(system.items)
        if geometric:
            items[var.item] = _seeded_surface(item, var)
        poses = geometry.relative_poses(items, distances + 1e-30j * thickness[:, j])
        derivatives[:, j] = np.array([geometry.inverse_pose(p)[:3].imag for p in poses]) / 1e-30
    return packed._replace(pose_derivatives=derivatives), np.zeros((len(system.items), columns))


def _vertex_tangent(thickness: np.ndarray, extra: int) -> np.ndarray:
    """面顶点 z 对变量的导数，形状 (面, P + extra)。"""
    out = np.zeros((thickness.shape[0], thickness.shape[1] + extra))
    out[1:, :thickness.shape[1]] = np.cumsum(thickness[:-1], axis=0)
    return out


def _run(system, primary, reference, variables, qx, qy, hx, hy, do_aim, thickness, primary_thickness, links, wanted, pupil):
    """追一批光线，返回 (out, 切向 (光线, 记录的面, P, 7), slot, error, vig)，切向里已含瞄准的隐函数项，没瞄准到的光线为 NaN。"""
    P = len(variables)
    n_ray = qx.size
    position_aim = do_aim and aim_by_position(system)
    extra = 2 if do_aim else 0
    x0, y0, z0, d = launched(system, qx, qy, hx, hy, do_aim)
    x0, y0, z0 = (np.ascontiguousarray(np.broadcast_to(v, qx.shape), dtype=float) for v in (x0, y0, z0))
    d = np.ascontiguousarray(d, dtype=float)
    dr, dz_ep = pupil
    real_slopes = (_image_slope_derivatives(primary, variables, primary_thickness, links if system is primary else _links(primary,variables), hx, hy, dz_ep)
                   if system.lens.field_type == "OP3" else None)
    seed = _launch_seed(system, n_ray, P, extra, qx, qy, hx, hy, dr, dz_ep, position_aim, x0, y0, z0, reference, real_slopes)
    if do_aim:
        _seed_aim_unknowns(seed, P, position_aim, d)
    slot = np.full(len(system.items), -1, np.int64)
    rows = sorted(set(wanted) | ({system.stop} if do_aim else set()))
    slot[rows] = np.arange(len(rows))
    packed, dz = _tangent_system(system, variables, thickness, extra)
    wavefront = isinstance(packed.P, tuple) and any(it.type == "GRID_PHA" for it in system.items)
    out, error, vig, tangents = kernel.trace(packed, x0, y0, z0, d, kernel.Tangents(seed, dz, *links, slot), wavefront=wavefront)
    if not do_aim:
        return out, tangents, slot, error, vig
    k = system.stop
    target = _target_tangent(system, primary, reference, variables, links if system is primary else _links(primary,variables), primary_thickness, dr, dz_ep)
    tx, ty = system.aim_target(qx, qy)
    # G = 0 只看光阑面：光阑之后才丢失的光线照样瞄准成功，它在丢失之前各面的导数要带隐函数项
    solved = (np.abs(out[:, k, 0] - tx) < 1e-8) & (np.abs(out[:, k, 1] - ty) < 1e-8)
    at_stop = tangents[:, slot[k]]
    J = np.stack([at_stop[:, P:, 0], at_stop[:, P:, 1]], axis=1)  # (光线, 交点分量, 未知量)
    solved &= np.abs(J[:, 0, 0] * J[:, 1, 1] - J[:, 0, 1] * J[:, 1, 0]) > 1e-300
    rhs = np.stack([at_stop[:, :P, 0] - qx[:, None] * target[:, 0], at_stop[:, :P, 1] - qy[:, None] * target[:, 1]], axis=1)
    da = np.zeros((n_ray, 2, P))
    if P and solved.any():
        da[solved] = -np.linalg.inv(J[solved]) @ rhs[solved]
    design = tangents[:, :, :P] + np.einsum("nsuc,nuj->nsjc", tangents[:, :, P:], da)
    # 没瞄准到的光线退回近轴发射，隐函数项不成立，这里也没有传播发射方向的导数：标 NaN，不给缺项的有限值
    design[~solved] = np.nan
    return out, design, slot, error, vig


def _phases(system, out, tangents, slot, chief_out, chief_tangents, row, reference, P):
    """各面累计的理想透镜相位，以同视场主光线为零；公式与浮点追迹共用 trace.lens_phase。"""
    def column(values, derivatives, k, c):
        return D.Dual(values[:, k, c], np.moveaxis(derivatives[:, slot[k], :, c], 0, 1))

    n_ray = out.shape[0]
    accumulated = D.Dual(np.zeros(n_ray), np.zeros((P, n_ray)))
    result = []
    for k, it in enumerate(system.items):
        if it.type == "PARAX_XY" or (it.type == "PARAXIAL" and it.focal):
            ray = [column(out, tangents, k, c) for c in (0, 1, 3, 4, 5)]
            chief = [column(chief_out, chief_tangents, k, c)[row] for c in (0, 1, 3, 4, 5)]
            accumulated = accumulated + lens_phase(reference[k], reference[k-1].n_after if k else 1., reference[k].n_after, *ray, *chief)
        result.append(accumulated)
    return result


def trace_ad(system: OpticalSystem, px, py, variables: list[Variable], theta,
             hx=0.0, hy=0.0, aim: bool | None = None, surfaces: list[int] | None = None) -> ADBlock:
    """一批光线的值和对变量的导数。``surfaces`` 是要切向的面号（默认全部）；光线多、变量多时只要像面能省内存。
    ``phase`` 列同 ``trace``，以同视场主光线为零。"""
    system = system_with_variables(system, variables, theta)
    return trace_at(system, px, py, variables, hx, hy, aim, surfaces, configuration_pickups=True)


def reference_at(primary, variables, *, configuration_pickups=False):
    """同一处方与变量表共用的主波长入瞳、近轴量及其偏导。"""
    p = len(variables)
    theta = [v.value(primary) for v in variables]
    thickness = np.zeros((len(primary.items),p))
    if configuration_pickups:
        thickness = thickness_sensitivity(primary,variables,theta)
    else:
        for j,v in enumerate(variables):
            if v.field == "thickness":
                thickness[v.item,j] = 1.
    items = _dual_items(primary,variables,theta,thickness)
    if primary.stop is None:
        pupil = np.zeros(p),np.zeros(p)
    elif primary.consider_breaks:
        pupil = _posed_pupil(primary,variables,thickness,items)
    else:
        pupil = _pupil(primary,items,primary,p)
    return items, thickness, pupil


def trace_at(system: OpticalSystem, px, py, variables: list[Variable], hx=0., hy=0.,
             aim: bool | None = None, surfaces: list[int] | None = None, *, configuration_pickups=False, prepared=None) -> ADBlock:
    """在已经应用结构与求解的处方上求局部偏导。"""
    from .trace import aiming

    theta = [v.value(system) for v in variables]
    px, py, hx, hy = np.broadcast_arrays(*(np.atleast_1d(np.asarray(v, dtype=float)) for v in (px, py, hx, hy)))
    px, py, hx, hy = (np.ascontiguousarray(v.ravel()) for v in (px, py, hx, hy))
    qx, qy = (np.ascontiguousarray(v.ravel(), dtype=float) for v in system.vignetted_pupil(px, py, hx, hy))
    do_aim = aiming(system) if aim is None else bool(aim) and system.stop is not None
    P = len(variables)
    primary = system.primary_system()
    if prepared is None:
        prepared = reference_at(primary,variables,configuration_pickups=configuration_pickups)
    reference, primary_thickness, pupil = prepared
    thickness = (thickness_sensitivity(system,variables,theta) if configuration_pickups and system is not primary
                 else primary_thickness)
    if aim is None and system.lens.direct_stop_aim and any(v.item == system.stop and v.field in ("curvature","param","before") for v in variables):
        do_aim = True
    links = _links(system, variables)
    index = [it.index for it in system.items]
    wanted = set(range(len(index))) if surfaces is None else {index.index(s) for s in surfaces}
    lenses = [k for k, it in enumerate(system.items) if it.type == "PARAX_XY" or (it.type == "PARAXIAL" and it.focal)]
    common = (primary, reference, variables)
    tail = (do_aim, thickness, primary_thickness, links, wanted | set(lenses), pupil)
    out, tangents, slot, error, vig = _run(system, *common, qx, qy, hx, hy, *tail)
    if lenses:
        fields, row = np.unique(np.stack([hx, hy], axis=1), axis=0, return_inverse=True)
        zero = np.zeros(len(fields))
        fx, fy = np.ascontiguousarray(fields[:, 0]), np.ascontiguousarray(fields[:, 1])
        cx, cy = (np.ascontiguousarray(np.ravel(v), dtype=float) for v in system.vignetted_pupil(zero, zero, fx, fy))
        chief_out, chief_tangents, _, _, _ = _run(system, *common, cx, cy, fx, fy, *tail)
        with np.errstate(divide="ignore", invalid="ignore"):
            local_items = reference if system is primary else _dual_items(system, variables, theta, thickness)
            phases = _phases(system, out, tangents, slot, chief_out, chief_tangents, np.ravel(row), local_items, P)
    else:
        phases = [D.Dual(np.zeros(px.size), np.zeros((P, px.size)))] * len(index)
    if out.shape[-1] > kernel.TANGENT:
        for k in np.flatnonzero(slot >= 0):
            phases[k] = phases[k] + D.Dual(out[:, k, 7], tangents[:, slot[k], :, 7].T)
    return ADBlock(out, tangents, slot, error, vig, phases, index)
