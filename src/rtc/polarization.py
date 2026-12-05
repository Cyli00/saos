"""几何追迹后的三维偏振传输。每个界面在实际传播方向上构造 Chipman 的横向场传输矩阵。"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .coating import CoatingFile, Coefficients, lens_catalog
from .material import Air, CatalogGlass, TableGlass
from .material.absorption import internal_transmission
from .system import OpticalSystem
from .trace import RayBlock, launched, trace


def polarization_system(lens, wavelength_um=None, **options):
    """构建可追迹 Jones 平面的系统。光线与标准平面相交，原始 Jones 参数留在后处理使用。"""
    if lens.raw.get("MODE", "MODE SEQ").split()[1:] != ["SEQ"] or any(s.type == "NONSEQCO" for s in lens.surfaces):
        raise NotImplementedError("polarization tracing requires sequential geometry throughout")
    jones = {s.index: s for s in lens.surfaces if s.type == "JONESMAT"}
    if not jones:
        return OpticalSystem(lens, wavelength_um, **options)
    surfaces = [replace(s, type="STANDARD", curvature=0., conic=0.) if s.index in jones else s for s in lens.surfaces]
    system = OpticalSystem(replace(lens, surfaces=surfaces), wavelength_um, **options)
    system.jones_surfaces = jones
    return system


def _unit(v):
    length = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.where(length == 0., 1., length)


def _basis(k, axis):
    x, y, z = np.eye(3)
    if axis == "x":
        p = _unit(np.cross(k, x))
        s = np.cross(p, k)
    else:
        s = _unit(np.cross(y, k) if axis == "y" else np.cross(k, z))
        p = np.cross(k, s)
    singular = np.linalg.norm(s, axis=-1) == 0
    if np.any(singular):
        ref = y if axis == "x" else x
        p[singular] = _unit(np.cross(k[singular], ref))
        s[singular] = np.cross(p[singular], k[singular])
    return s, p


def transfer_field(e, incoming, outgoing, normal, cs, cp, reflect):
    """对每条光线施加界面的 s/p 复系数，返回局部三维复电场。方向与法线均为单位向量。"""
    s = _unit(np.cross(normal, incoming))
    near = 1 - np.abs(np.sum(normal * incoming, axis=-1)) <= 1e-8
    if np.any(near):
        # 真机在近法向按局部 Ey 是否为零切换 s 参考方向，各向异性理想膜的响应因而依赖入射态。
        k = incoming[near]
        l, m, n = k.T
        use_x = np.abs(e[near, 1]) != 0
        a = np.where(use_x, np.abs(n), 0.)
        b = np.where(use_x, 0., np.abs(n))
        fallback = np.column_stack((a, b, -np.sign(n) * np.where(use_x, l, m)))
        fallback[n == 0] = [0., 0., 1.]
        s[near] = _unit(fallback)
    p = np.cross(incoming, s)
    pout = _unit(np.cross(outgoing, s))
    sout = np.cross(pout, outgoing)
    if reflect:
        pout = -pout
    return (np.asarray(cs) * np.sum(s * e, axis=-1))[:, None] * sout + (np.asarray(cp) * np.sum(p * e, axis=-1))[:, None] * pout


@dataclass
class PolarizedRays:
    rays: RayBlock
    field: np.ndarray
    basis_fields: np.ndarray
    coefficients: list[Coefficients]
    reporting_surface: list[int]
    linear: np.ndarray

    def intensity(self, surface=-1, *, unpolarized=False):
        """每条光线在该列面的累计能流；渐晕单独保存在 rays.vig。"""
        if unpolarized:
            return np.sum(abs(self.basis_fields[:, surface]) ** 2, axis=(-2, -1)) / 2
        return np.sum(abs(self.field[:, surface]) ** 2, axis=-1)

    def ellipse(self, surface=-1):
        """在本面局部 xy 平面的半长轴、半短轴和长轴角（度）。"""
        x, y = self.field[:, surface, :2].T
        a, b = abs(x) ** 2, abs(y) ** 2
        cross = x * y.conj()
        delta = np.hypot(a - b, 2 * cross.real)
        major = np.sqrt((a + b + delta) / 2)
        minor = np.abs(cross.imag) / np.where(major == 0., 1., major)
        return major, minor, (np.rad2deg(np.arctan2(2 * cross.real, a - b)) / 2) % 180


def polarization_trace(system, px, py, hx=0., hy=0., *, catalog=None, polarization=None, last_surface=None):
    """追迹归一化光瞳与视场，到指定的原生面号为止。field 轴为光线、面、局部 xyz；basis_fields 另含 X/Y 两种输入。"""
    px, py, hx, hy = (a.ravel() for a in np.broadcast_arrays(*map(np.atleast_1d, (px, py, hx, hy))))
    start = launched(system, *system.vignetted_pupil(px, py, hx, hy), hx, hy, None)
    block = trace(system, px, py, hx, hy, start=start)
    if last_surface is not None and last_surface != block.surface_index[-1]:
        end = block.surface_index.index(last_surface) + 1
        block = RayBlock(*(v[:, :end] for v in (block.x, block.y, block.z, block.l, block.m, block.n, block.opl, block.phase)),
                         block.error, block.vig, block.surface_index[:end])
    return propagate(system, block, start, catalog=catalog, polarization=polarization)


def propagate(system, block, start, *, catalog=None, polarization=None):
    """给定发射点/方向及 RayBlock，逐面返回指定态及两个正交输入态的三维复电场。"""
    lens = system.lens
    pol = polarization or lens.polarization
    items = system.items[:len(block.surface_index)]
    if catalog is None and any(it.surface.coating for it in items):
        catalog = lens_catalog(lens)
    elif catalog is None:
        catalog = CoatingFile()
    if pol.axis not in ("x", "y", "z"):
        raise ValueError("invalid polarization reference axis")
    jones = np.array([pol.jx, pol.jy]) * np.exp(1j * np.deg2rad([pol.x_phase, pol.y_phase]))
    norm = np.linalg.norm(jones)
    if not np.isfinite(norm) or norm == 0:
        raise ValueError("expected finite nonzero Jones vector")
    jones /= norm
    if lens.apodization != "Uniform":
        raise NotImplementedError("nonuniform pupil apodization in polarization trace")
    incoming = np.broadcast_to(np.asarray(start[3]), (len(block.x), 3))
    s, p = _basis(incoming, pol.axis)
    states = [jones[0] * s + jones[1] * p, s.astype(complex), p.astype(complex)]
    n_rays, n_surfaces = block.x.shape
    out = np.empty((3, n_rays, n_surfaces, 3), dtype=complex)
    coefficients = []
    reporting_surface = []
    linear = np.ones(n_rays, dtype=bool)
    linear_by_surface = []
    previous_position = np.column_stack([np.broadcast_to(coord, (n_rays,)) for coord in start[:3]])
    previous_medium = Air()
    primary = system.lens.wavelengths[system.lens.primary_wave - 1][0]
    units = {"MM": 1., "CM": 10., "M": 1000., "IN": 25.4}.get(system.lens.units)
    if units is None:
        raise NotImplementedError(f"polarization length unit {system.lens.units}")
    for k, item in enumerate(items):
        if hasattr(item.shape, "profile_kind") or item.type in {"PARAXIAL", "BINARY_2", "FRESNELS", "NONSEQCO"}:
            raise NotImplementedError(f"polarization propagation for {item.type}")
        if item.surface.coating_pickups:
            raise NotImplementedError("coating layer pickups")
        pose = item.launch_pose()
        rot = pose[:3, :3]
        x, y, z = (v[:, k] for v in (block.x, block.y, block.z))
        pos = np.column_stack((x, y, z)) @ rot.T + pose[:3, 3]
        invalid = (block.error != 0) & (np.abs(block.error) <= item.index)
        incoming_local = incoming @ rot
        outgoing_local = np.column_stack([v[:, k] for v in (block.l, block.m, block.n)]) * item.sign
        if k == 0 and not system.finite_object:
            path = pos[:, 2] / incoming[:, 2]
        else:
            path = np.sum((pos - previous_position) * incoming, axis=-1)
        path = np.where(invalid, 0., path) * units
        n_in, n_out = abs(system.n_before(k)), abs(item.n_after)
        it = internal_transmission(previous_medium.glass, system.wavelength, path) if isinstance(previous_medium, (CatalogGlass, TableGlass)) else 1.
        factor = np.sqrt(it) * np.exp(-2j * np.pi * path * n_in * 1000 / system.wavelength)
        if item.type != "COORDBRK":
            _, zx, zy = item.shape.sag(x, y)
            normal = _unit(np.column_stack((-zx, -zy, np.ones_like(z))))
            cosine = np.abs(np.sum(normal * incoming_local, axis=1))
            angle = np.rad2deg(np.arccos(np.clip(np.where(invalid, 1., cosine), 0, 1)))
            kwargs = dict(mirror=item.reflect, reverse=isinstance(item.medium, Air) and not isinstance(previous_medium, Air),
                          x=x, y=y, curvature=item.surface.curvature, modifiers=item.surface.coating_layers)
            args = (item.surface.coating, system.wavelength, primary, n_in, n_out, angle)
            c = catalog.coefficients(*args, **kwargs)
            ray_c = catalog.coefficients(*args, **kwargs, ray_phase=True) if pol.convert_phase and item.surface.coating else c
            cs, cp = (ray_c.rs, ray_c.rp) if item.reflect else (ray_c.ts, ray_c.tp)
            linear &= ~((1 - cosine <= 1e-8) & (abs(np.asarray(cs) - cp) > 1e-13))
        else:
            c = coefficients[-1] if coefficients else Coefficients(0., 0., 1., 1.)
        matrix = None
        jones_surface = getattr(system, "jones_surfaces", {}).get(item.index)
        if jones_surface is not None:
            params = jones_surface.params
            matrix = np.array([complex(params.get(i, 0.), params.get(i + 1, 0.)) for i in (1, 3, 5, 7)]).reshape(2, 2)
        for j, e in enumerate(states):
            local = (e @ rot) * factor[:, None]
            if item.type != "COORDBRK":
                local = transfer_field(local, incoming_local, outgoing_local, normal, cs, cp, item.reflect)
            if matrix is not None:
                # 真机只对局部 Ex、Ey 作用 Jones 矩阵，保留 Ez 后再投影到出射光线的横平面（jones.json 斜入射 14° 逐分量对过）
                local[:, :2] = local[:, :2] @ matrix.T
                local -= np.sum(outgoing_local * local, axis=-1)[:, None] * outgoing_local
            local[invalid] = np.nan
            out[j, :, k] = local
            states[j] = local @ rot.T
        linear_by_surface.append(linear.copy())
        reporting_surface.append(reporting_surface[-1] if item.type == "COORDBRK" and reporting_surface else k)
        coefficients.append(c)
        if not item.reflect and item.type != "COORDBRK":
            previous_medium = item.medium
        incoming = outgoing_local @ rot.T
        previous_position = pos
    return PolarizedRays(block, out[0], out[1:].transpose(1, 2, 3, 0), coefficients, reporting_surface, np.stack(linear_by_surface, axis=1))
