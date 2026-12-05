"""对已应用结构与求解的处方传播切向，再按评价函数行组成残差和约束。"""

from __future__ import annotations

from copy import copy
from types import SimpleNamespace

import numpy as np

from rtc import adtrace, geometry, grating, kernel, lens_data, solves
from rtc.system import paraxial_rays
from saos.backend import rtc_lens, rtc_merit as merit

EPS = 1e-30
DERIVATIVE_UNAVAILABLE = (NotImplementedError, ValueError, FloatingPointError, ZeroDivisionError, np.linalg.LinAlgError)
FIELDS = {"CTVA": "thickness", "CVVA": "curvature", "COVA": "conic"}
RAY = dict(zip(("REAX", "REAY", "REAZ", "REAA", "REAB", "REAC"), "xyzlmn"))


def seeded(value, derivative):
    return np.asarray(value)[..., None] + (1j * EPS) * derivative


def tangent(value):
    return np.imag(value) / EPS


class Prescription:
    def __init__(self, problem):
        self.problem = problem
        self.backend = problem.backend
        self.system = self.backend._system(self.backend.lens.primary_wave)
        self.zero = np.zeros(len(problem.keys))
        self.variables = []
        self.chain = []
        self.cells = {}
        self.indices = {it.index: i for i, it in enumerate(self.system.items)}
        self.unsupported = np.zeros(len(problem.keys), bool)
        self.sizes = None
        self.cache = {}
        eye = np.eye(len(problem.keys))
        for j, key in enumerate(problem.keys):
            if key.startswith("config."):
                continue
            index, name = key.split(".", 1)
            if int(index) not in self.indices:
                self.unsupported[j] = True
            else:
                self.cells[int(index), name] = eye[j]
        lens = self.backend.lens
        for op, index, par in lens.row_keys():
            name = {
                "THIC": "thickness",
                "CRVT": "curvature",
                "PRAM": f"par{par}",
                "SDIA": "semi_diameter",
                "CONN": "conic",
            }.get(op)
            cell = lens.cell(op, index, self.backend.config, par)
            if cell is None:
                continue
            factor = 1.0
            while cell.solve_code == 2:
                factor *= cell.pickup_terms[0]
                cell = lens.pickup_cell(cell)
            if cell.solve_code > 2:
                raise NotImplementedError
            row = lens.row_keys().index((cell.op, cell.surface, cell.param)) + 1
            key = f"config.{cell.config}.{row}"
            if key in problem.keys:
                if name is None or index not in self.indices:
                    self.unsupported[problem.keys.index(key)] = True
                else:
                    self.cells[index, name] = eye[problem.keys.index(key)] * factor
        for (index, name), deriv in list(self.cells.items()):
            self.add(index, name, deriv)
        for surface in lens.surfaces:
            material = surface.solves.get("material")
            if material and material.kind == "SurfacePickup":
                for field in ("nd", "vd", "nd_offset", "vd_offset"):
                    derivative = self.cell(material.reference, field)
                    if derivative.any():
                        self.add(surface.index, field, derivative)
        for surface in lens.surfaces:
            chief_derivs = None
            for col in sorted(surface.solves, key=solves.column_order):
                solve = surface.solves[col]
                if col == "material" or (
                    not self.backend.standalone and solves.recompute_issue(lens, surface.index, solve)
                ):
                    continue
                name = "curvature" if col == "radius" else col
                if solve.kind == "Maximum":
                    if lens.num_configs > 1 and (
                        (surface.is_stop and lens.aperture_type == "FLOA")
                        or self.system.items[self.indices[surface.index]].shape.links("semi_diameter")
                    ):
                        raise NotImplementedError
                    continue
                index = surface.index
                if solve.kind == "PickupChiefRay":
                    if chief_derivs is None:
                        local = solves.chief_ray_parameter_derivatives(self.system, index, self.variables)
                        chief_derivs = {key: self.project(value) for key, value in local.items()}
                    deriv = chief_derivs[col]
                elif solve.kind == "SurfacePickup":
                    source = solves.COLUMN_CODES.get(solve.source) if solve.source else col
                    field = "curvature" if source == "radius" else source
                    deriv = solve.scale * self.cell(solve.reference, field)
                    if source == "radius" and col != "radius":
                        cv = lens.surface(solve.reference).curvature
                        deriv = -deriv / cv**2 if cv else self.zero
                    if source == "semi_diameter" and not lens.surface(solve.reference).semi_fixed:
                        raise NotImplementedError
                elif solve.kind in ("MarginalRayHeight", "ChiefRayHeight") and not solve.zone:
                    row = self.paraxial(solve.kind == "ChiefRayHeight")[self.indices[index]]
                    deriv = tangent((solve.value - row[0]) / row[2])
                elif solve.kind == "MarginalRayHeight":
                    block = self.trace(self.system, 0.0, solve.zone, 0.0, 0.0)
                    at = self.at(block, index)
                    deriv = tangent(at["z"][0] + (solve.value - at["y"][0]) * at["n"][0] / at["m"][0])
                elif solve.kind == "EdgeThickness":
                    a, b = self.system.items[self.indices[index] : self.indices[index] + 2]
                    h = solve.zone or self.radius(a, 1)
                    deriv = tangent(self.sag(a, h) - self.sag(b, h))
                elif solve.kind == "OpticalPathDifference":
                    partial = copy(self)
                    partial.zero = np.r_[self.zero, 0.0]
                    partial.variables = self.variables.copy()
                    partial.chain = [np.r_[d, 0.0] for d in self.chain]
                    partial.cells = {key: np.r_[d, 0.0] for key, d in self.cells.items()}
                    partial.cache = {}
                    partial.add(index, "thickness", np.r_[self.zero, 1.0])
                    wave = self.system.lens.primary_wave
                    key = wave, 0.0, 0.0
                    pupils = {key: {"rays": slice(0, 2), "index": {(0.0, 0.0): 0, (0.0, solve.zone): 1}}}
                    batch = tuple(np.array(a) for a in ([0.0, 0.0], [0.0, solve.zone], [0.0, 0.0], [0.0, 0.0]))
                    segment = merit.Segment(0, 0, {}, pupils, {key}, {wave: batch})
                    entry = partial.batch(segment)[0][key]
                    if "opd" not in entry:
                        raise NotImplementedError
                    slope = tangent(entry["opd"][1])
                    if not np.all(np.isfinite(slope)) or abs(slope[-1]) < 1e-14:
                        raise NotImplementedError
                    deriv = -slope[:-1] / slope[-1]
                elif solve.kind == "PupilPosition":
                    sy = self.system._field_scale()[1]
                    if not sy:
                        raise NotImplementedError
                    ray = self.at(self.trace(self.system, 0.0, 0.0, 0.0, 0.01 / sy), index)
                    deriv = tangent((ray["z"] - ray["y"] * ray["n"] / ray["m"])[0])
                elif solve.kind in ("CocentricRadius", "CocentricSurface", "CenterOfCurvature"):
                    ref = solve.reference
                    d = -sum((self.cell(i, "thickness") for i in range(ref, index)), self.zero)
                    if solve.kind != "CocentricSurface":
                        cv = lens.surface(ref).curvature
                        if not cv:
                            raise NotImplementedError
                        d = d - self.cell(ref, "curvature") / cv**2
                    deriv = d if col == "thickness" else -(surface.curvature**2) * d
                elif col == "radius" and solve.kind in solves.RADIUS:
                    k = self.indices[index]
                    indices = seeded(
                        [it.n_after for it in self.system.items],
                        self.project(adtrace.index_derivatives(self.system, self.variables)),
                    )
                    n1, n2 = (indices[k - 1] if k else 1.0), indices[k]
                    if solve.kind == "ElementPower":
                        previous = self.system.items[k - 1]
                        if previous.type not in ("STANDARD", "EVENASPH"):
                            raise NotImplementedError
                        cv = seeded(
                            previous.shape.vertex_curvature("y"),
                            self.cell(previous.index, "curvature")
                            + (2 * self.cell(previous.index, "par1") if previous.type == "EVENASPH" else 0.0),
                        )
                        phi = (n1 - (indices[k - 2] if k > 1 else 1.0)) * cv
                        t = seeded(previous.thickness, self.cell(previous.index, "thickness"))
                        curvature = (solve.value - phi) / ((n2 - n1) * (1 - t * phi / n1))
                    else:
                        h, u, _ = self.paraxial(solve.kind.startswith("Chief"))[k]
                        if solve.kind == "Aplanatic" or solve.kind.endswith("Normal"):
                            curvature = -u / h * (1 + n2 / n1 if solve.kind == "Aplanatic" else 1.0)
                        else:
                            angle = -0.5 / solve.value if solve.kind == "FNumber" else solve.value
                            if solve.kind == "ChiefRayAngle":
                                curvature = (n1 * u - n2 * angle) / ((n2 - n1) * h)
                                if not np.allclose(n2.real, 1.0, rtol=0, atol=1e-15):
                                    raise NotImplementedError
                            else:
                                angle *= np.sign(n2.real[0])
                                curvature = (
                                    (n1 * u - n2 * angle) / ((n2 - n1) * h) * (1 - (1 - np.sign(n2.real) / n2) ** 10)
                                )
                    deriv = tangent(curvature)
                elif solve.kind in ("Position", "Compensator"):
                    if solve.kind == "Compensator":
                        deriv = -self.cell(solve.reference, "thickness")
                    else:
                        r = (
                            range(solve.reference, index)
                            if solve.reference <= index
                            else range(index + 1, solve.reference)
                        )
                        deriv = -sum((self.cell(i, "thickness") for i in r), self.zero)
                else:
                    raise NotImplementedError
                self.add(index, name, deriv)

        if any(
            it.shape.mode in (kernel.ALTERNATE, kernel.ABCD, kernel.ZONE_PLATE)
            or it.type in ("GRID_PHA", "CUSPLINE")
            or getattr(it.shape, "basis", None) == grating.ELLIPTICAL2
            for it in self.system.items
        ):
            for variable, derivative in zip(self.variables, self.chain):
                if variable.field in ("nd", "vd", "nd_offset", "vd_offset"):
                    self.unsupported |= derivative != 0

        if self.system.consider_breaks:
            for variable, derivative in zip(self.variables, self.chain):
                if variable.field == "grid" and variable.item <= self.system.stop:
                    self.unsupported |= derivative != 0

        normalized = [it for it in self.system.items if not it.surface.semi_fixed and it.shape.links("semi_diameter")]
        if normalized:
            self.sizes = self.automatic_sizes()
            for it in normalized:
                self.add(it.index, "semi_diameter", self.sizes[it.index])

    def cell(self, index, name):
        return self.cells.get((index, name), self.zero)

    def add(self, index, name, derivative):
        """设定一格对设计变量的导数；同一格再次设定（求解重算了被直接扰动的格）时替换先前的导数。"""
        self.cells[index, name] = derivative
        if name.startswith("par"):
            field, param = "param", int(name[3:])
        elif name.startswith("grid"):
            field, param = "grid", int(name[4:])
        else:
            field, param = name, 0
        variable = adtrace.Variable(self.indices[index], field, param)
        if variable in self.variables:
            k = self.variables.index(variable)
            del self.variables[k], self.chain[k]
            self.cache.clear()
        if not np.any(derivative):
            return
        self.cache.clear()
        self.variables.append(variable)
        self.chain.append(derivative)

    def project(self, d):
        if not self.chain:
            return np.zeros((*d.shape[:-1], len(self.zero)))
        if "projection" not in self.cache:
            matrix = np.asarray(self.chain)
            self.cache["projection"] = None if np.array_equal(matrix, np.eye(len(self.zero))) else matrix
        matrix = self.cache["projection"]
        return d if matrix is None else d @ matrix

    def reference(self):
        if "reference" not in self.cache:
            self.cache["reference"] = adtrace.reference_at(self.system, self.variables)
        return self.cache["reference"]

    def pupil(self):
        items, _, (dr, dz) = self.reference()
        ep, radius = self.system.pupil_reference()
        return items, seeded(ep, self.project(dz)), seeded(radius, self.project(dr))

    def paraxial(self, chief, hy=1.0, wave=None):
        from rtc.seidel import max_field

        system = self.system if wave is None else self.backend._system(wave)
        _, ep, radius = self.pupil()
        slope = np.tan(np.radians(max_field(system) * hy))
        if system.finite_object:
            span = ep + system.object_thickness
            if chief:
                height = max_field(system) * hy if system.lens.field_type == "OP1" else -slope * span
                u = -height / span
                h = height + u * system.object_thickness
            else:
                u = radius / span
                h = u * system.object_thickness
        else:
            h, u = (-slope * ep, slope) if chief else (radius, 0.0)
        key = "paraxial", system
        if key not in self.cache:
            items, thick, _ = self.reference()
            if system is not self.system:
                items = adtrace._dual_items(system, self.variables, [v.value(system) for v in self.variables], thick)

            def transfer(height, slope):
                path = paraxial_rays(items, height, slope, system.n_before(0))
                return np.array([[self.to_design(v) for v in row] for row in path])

            self.cache[key] = transfer(1.0, 0.0), transfer(0.0, 1.0)
        a, b = self.cache[key]
        return a * h + b * u

    def to_design(self, v):
        if hasattr(v, "d") and v.d.size:
            return seeded(v.v, self.project(v.d))
        return seeded(getattr(v, "v", v), self.zero)

    def frame(self, sys, index, ref=None):
        key = ("frame", index, ref)
        if key in self.cache:
            return self.cache[key]
        poses = []
        origin = np.eye(4)
        if sys.finite_object:
            origin[2, 3] = -sys.object_thickness
        thickness = np.array([it.thickness for it in sys.items])
        for j, var in enumerate(self.variables):
            items = sys.items.copy()
            items[var.item] = adtrace._seeded_surface(items[var.item], var)
            dist = thickness.astype(complex)
            if var.field == "thickness":
                dist[var.item] += 1j * EPS
            absolute = [origin]
            matrix = np.eye(4)
            for transform in geometry.relative_poses(items, dist):
                matrix = matrix @ transform
                absolute.append(matrix)
            poses.append(
                (geometry.inverse_pose(absolute[ref]) @ absolute[index] if ref is not None else absolute[index]).imag
                / EPS
            )
        if ref is not None:
            rotation, offset = sys.global_matrix(index, ref)
            pose = np.column_stack((rotation, offset))
        else:
            pose = sys.items[self.indices[index]].launch_pose()[:3]
        jac = self.project(np.moveaxis(np.asarray(poses)[:, :3], 0, -1)) if poses else np.zeros((3, 4, len(self.zero)))
        self.cache[key] = seeded(pose, jac)
        return self.cache[key]

    def trace(self, system, px, py, hx, hy, aim=None, surfaces=None):
        if self.problem.budget:
            self.problem.budget.check()
        return adtrace.trace_at(
            system, px, py, self.variables, hx, hy, aim, surfaces=surfaces, prepared=self.reference()
        )

    def at(self, block, index):
        return {name: seeded(d.v, self.project(d.d.T)) for name, d in block.at(index).items()}

    def automatic_sizes(self):
        sys = self.system
        maxima = np.zeros(len(sys.items))
        deriv = np.zeros((len(sys.items), len(self.zero)))

        def rays(wave, hx, hy, px, py):
            block = self.trace(self.backend._system(wave), px, py, hx, hy)
            x, y = block.out[:, :, 0], block.out[:, :, 1]
            radius = np.hypot(x, y)
            good = (block.error[:, None] == 0) | (np.abs(block.error[:, None]) > block.surface_index)
            radius = np.where(good & np.isfinite(radius), radius, 0.0)
            for k, ray in enumerate(np.argmax(radius, axis=0)):
                h = radius[ray, k]
                if h > maxima[k]:
                    maxima[k] = h
                    dxy = block.tangents[ray, block.slot[k], :, :2]
                    deriv[k] = self.project(dxy @ [x[ray, k] / h, y[ray, k] / h])
            return SimpleNamespace(surface_index=block.surface_index, error=block.error, x=x, y=y)

        rtc_lens.auto_semi_diameters(sys, sys.lens, len(sys.lens.active_wavelengths), rays)
        percent = abs(float(sys.lens.raw.get("SDMA", "SDMA 0 1 0").split()[1]))
        return {
            it.index: deriv[k] * (1.0 if it.is_stop or it.is_image else 1.0 + percent * 0.01)
            for k, it in enumerate(sys.items)
            if not it.surface.semi_fixed
        }

    def radius(self, it, mode):
        solve = it.surface.solves.get("semi_diameter")
        if solve and solve.kind == "Maximum" and self.system.lens.num_configs > 1:
            raise NotImplementedError
        if it.surface.semi_fixed or (
            "semi_diameter" in it.surface.solves and it.surface.solves["semi_diameter"].kind != "Maximum"
        ):
            d = self.cell(it.index, "semi_diameter")
        elif not self.backend.standalone and not any(
            "semi_diameter" in s.solves and s.solves["semi_diameter"].kind == "Maximum"
            for s in self.system.lens.surfaces
        ):
            d = self.zero
        else:
            if self.sizes is None:
                self.sizes = self.automatic_sizes()
            d = self.sizes[it.index]
        if not mode and it.surface.mech_semi_diameter < it.semi:
            return seeded(
                it.surface.mech_semi_diameter, self.zero if it.surface.mech_fixed or it.surface.semi_fixed else d
            )
        return seeded(it.semi, d)

    def sag(self, it, h, axis=(0.0, 1.0)):
        if it.type in ("GRID_SAG", "GRID_PHA", "CUSPLINE", "XCUSPLIN", "ZONEPLAT",
                        "BINARY_3", "BINARY_4", "XFRESNEL", "CFRESNEL", "GEN_FRES"):
            raise NotImplementedError
        if it.type in ("PARAXIAL", "PARAX_XY", "FRESNELS"):
            return seeded(0.0, self.zero)
        if it.shape.kind not in ("STANDARD", "EVENASPH"):
            height = float(np.asarray(h).real.flat[0])
            x, y = axis[0] * height, axis[1] * height
            row = it.shape.row()
            z, zx, zy = kernel._sag(row, x, y)
            d = self.zero + (zx * axis[0] + zy * axis[1]) * tangent(h)
            for v, chain in zip(self.variables, self.chain):
                if v.item == self.indices[it.index]:
                    for col, scale in it.shape.links(v.field, v.param):
                        if col < kernel.FOCAL or (col >= kernel.ROW and not it.shape.diffractive):
                            partial = kernel._sag_derivative(row, col, x, y, z, zx, zy)[0]
                            d += scale * partial * chain
            return seeded(z, d)
        i, s = it.index, it.surface
        c = seeded(s.curvature, self.cell(i, "curvature"))
        k = seeded(s.conic, self.cell(i, "conic"))
        z = c * h * h / (1 + np.sqrt(1 - (1 + k) * (c * h) ** 2))
        if it.type == "EVENASPH":
            for j in set(s.params) | {
                v.param for v in self.variables if v.item == self.indices[i] and v.field == "param"
            }:
                if 1 <= j <= 8:
                    z += seeded(s.params.get(j, 0.0), self.cell(i, f"par{j}")) * h ** (2 * j)
        return z

    def mce_cell(self, label):
        _, cfg, row = label.split(".")
        lens = self.backend.lens
        keys = lens.row_keys()
        op, surface, par = keys[int(row)-1]
        cell = lens.cell(op, surface, int(cfg), par)
        scale = 1.
        while cell.solve_code == 2:
            scale *= cell.pickup_terms[0]
            cell = lens.pickup_cell(cell)
        if cell.solve_code > 2:
            raise NotImplementedError
        key = f"config.{cell.config}.{keys.index((cell.op, cell.surface, cell.param))+1}"
        return np.array([scale if v == key else 0. for v in self.problem.keys])

    def component(self, kind, i, row):
        name = FIELDS.get(kind) or ("par" + str(row.int2) if kind == "PMVA" else None)
        if name or kind in lens_data.CENTER_RANGE:
            return self.cell(i, name or "thickness")
        if kind in lens_data.GLASS_RANGE:
            while i >= 1 and self.system.items[i - 1].reflect:
                i -= 1
            return self.cell(i, lens_data.GLASS_RANGE[kind])
        if kind in ("MNCV", "MXCV"):
            return self.cell(i, "curvature")
        if i not in self.indices:
            raise NotImplementedError
        if kind in lens_data.EDGE_RANGE or kind in ("ETGT", "ETLT", "ETVA", "TTGT", "TTLT", "TTVA"):
            a, b = self.system.items[i - 1 : i + 1]
            zone = (min(abs(row.data[0]), 1.0) or 1.0) if kind in lens_data.EDGE_RANGE else 1.0
            axis = lens_data.AXES[0 if kind in lens_data.EDGE_RANGE else row.int2]
            if kind.startswith(("XN", "XX")) and any(
                it.shape.kind not in ("STANDARD", "EVENASPH", "PARAXIAL") for it in (a, b)
            ):
                angles = np.arange(16) * (np.pi / 8)
                axes = zip(np.cos(angles), np.sin(angles))
            else:
                axes = [axis]
            radii = [self.radius(it, row.data[1]) for it in (a, b)]
            if not row.data[1] and kind not in ("TTGT", "TTLT", "TTVA"):
                for k, it in enumerate((a, b)):
                    clear = lens_data._circular_edge(it).semi
                    if clear < radii[k].real[0]:
                        radii[k] = seeded(clear, self.zero)
            ha, hb = (radius * zone for radius in radii)
            edges = []
            for axis in axes:
                sa, sb = self.sag(a, ha, axis), self.sag(b, hb, axis)
                if kind in ("TTGT", "TTLT", "TTVA"):
                    sa, sb = sa * a.sign, sb * a.sign
                    return self.cell(i, "thickness") * a.sign + tangent(
                        np.where(sb.real > 0, sb, 0.0) - np.where(sa.real < 0, sa, 0.0)
                    )
                edges.append(sb - sa)
            choose = np.argmax if kind.startswith("XX") else np.argmin
            return self.cell(i, "thickness") + tangent(edges[choose([v.real.flat[0] for v in edges])])
        if kind == "SSAG":
            x, y = row.data[:2]
            radius = np.hypot(x, y)
            axis = (x / radius, y / radius) if radius else lens_data.AXES[0]
            return tangent(self.sag(self.system.items[i - 1], radius, axis))
        if kind in ("DMVA", "DMGT", "DMLT"):
            it = self.system.items[i - 1]
            if row.data[1]:
                return 2 * tangent(self.radius(it, 1))
            if it.surface.mech_fixed or it.surface.semi_fixed:
                return self.cell(i, "mech_semi_diameter") * 2
            return 2 * tangent(self.radius(it, 1))
        if kind in ("MNSD", "MXSD"):
            return tangent(self.radius(self.system.items[i - 1], 1))
        raise NotImplementedError

    def probe(self, sys, x, y, z, u, v, index):
        from rtc import kernel

        inputs = np.stack([np.broadcast_to(a, self.zero.shape) for a in (x, y, z, u, v)])
        direction = np.stack((inputs[3], inputs[4], np.ones_like(inputs[3])))
        direction /= np.sqrt(np.sum(direction**2, axis=0))
        p = len(self.variables)
        thickness = np.zeros((len(sys.items), p))
        for j, var in enumerate(self.variables):
            if var.field == "thickness":
                thickness[var.item, j] = 1.0
        packed, dz = adtrace._tangent_system(sys, self.variables, thickness, 6)
        seeds = np.zeros((1, p + 6, 7))
        seeds[0, p:, :6] = np.eye(6)
        slot = np.full(len(sys.items), -1, np.int64)
        slot[index] = 0
        launch = np.vstack((inputs[:3], direction))
        out, error, _, deriv = kernel.trace(
            packed,
            *launch[:3, 0].real[:, None],
            launch[3:, 0].real[None, :],
            kernel.Tangents(seeds, dz, *adtrace._links(sys, self.variables), slot),
        )
        if error[0] and abs(error[0]) <= sys.items[index].index:
            raise NotImplementedError
        jac = deriv[0, 0]
        state = seeded(out[0, index], self.project(jac[:p].T) + jac[p:].T @ tangent(launch))
        return dict(zip(("x", "y", "z", "l", "m", "n", "opl"), state))

    def aimed_probe(self, field, py, maximum, ep, radius):
        sys = self.system
        span = ep + sys.object_thickness
        finite = sys.finite_object
        slope = np.tan(np.deg2rad(field))
        obj_y = field if sys.lens.field_type == "OP1" else -span * slope if finite else 0.0
        unit = radius / span if finite else radius
        z = -sys.object_thickness if finite else ep
        coordinate = (py * radius - obj_y) / span if finite else py * radius

        def shoot(value, index):
            return self.probe(sys, 0.0, obj_y if finite else value, z, 0.0, value if finite else slope, index)

        if sys.lens.aperture_type == "FLOA":
            stop = sys.items[sys.stop]
            target = seeded(stop.semi, self.cell(stop.index, "semi_diameter"))
        elif sys.lens.ray_aiming == 1:
            height = self.paraxial(False)[sys.stop][0]
            target = np.sign(height.real) * height
        else:
            a = self.probe(
                sys,
                0.0,
                0.0 if finite else radius,
                -sys.object_thickness if finite else 0.0,
                0.0,
                radius / span if finite else 0.0,
                sys.stop,
            )
            target = a["y"] if finite else np.sign(a["y"].real) * a["y"]
        shift = sys.lens.pupil_shift
        dz = shift[0] if shift else 0.0
        if dz:
            if finite:
                coordinate = (py * radius - obj_y) / (span + dz)
            elif maximum:
                coordinate -= slope * dz * abs(field / maximum)
        if py and sys.lens.aiming_cache:
            if np.any(sys.lens.vignetting):
                raise NotImplementedError
            sample = self.at(self.trace(sys, 0.0, [0.0, 0.5, 1.0], 0.0, 0.0, True), sys.items[0].index)
            values = sample["y"] / (sample["z"] + sys.object_thickness) if finite else sample["y"]
            diff = np.diff(values, axis=0)
            coordinate = values[0] + py * (2 * diff[0] + (2 * py - 1) * (diff[1] - diff[0]))
        old = coordinate
        previous = None
        for _ in range(40):
            miss = shoot(coordinate, sys.stop)["y"] / target - py
            if abs(miss.real[0]) < 1e-8:
                return shoot(coordinate, -1)
            if previous is None:
                delta = -0.5 * unit * miss
            elif abs((miss - previous).real[0]) >= 1e-7:
                delta = -0.9999 * miss * (coordinate - old) / (miss - previous)
            else:
                delta = -unit * (0.5 if finite else 0.25) * miss
            old, previous = coordinate, miss
            coordinate = coordinate + delta
        raise NotImplementedError

    def exit_position(self):
        from rtc.system import AXIAL_PUPIL_PROBE_TYPES, skew_exit_position

        if "exit" in self.cache:
            return self.cache["exit"]
        sys = self.system
        if sys.stop is None:
            return seeded(0.0, self.zero)
        _, ep, radius = self.pupil()
        maximum = max((np.hypot(x, y) for x, y, _ in sys.lens.fields), default=0.0)
        paired = sys.has_pose or any(getattr(it.shape, "real_exit_pupil", False) for it in sys.items)
        axial = all(it.type in AXIAL_PUPIL_PROBE_TYPES for it in sys.items)
        if not paired and not axial:
            a, b = self.exit_paraxial()
            return -b[0] / b[2]
        if sys.lens.field_type not in ("ANGLE", "OP1", "OP4"):
            raise NotImplementedError

        def shoot(field):
            if sys.lens.ray_aiming and not paired:
                return self.aimed_probe(field, 0.0, maximum, ep, radius)
            span = ep + sys.object_thickness
            slope = (
                -field / span
                if sys.finite_object and (paired or sys.lens.field_type == "OP1")
                else np.tan(np.deg2rad(field))
            )
            if sys.lens.ray_aiming:
                _, sy = sys._field_scale()
                if not sy or np.any(sys.lens.vignetting):
                    raise NotImplementedError
                a = self.at(self.trace(sys, 0.0, 0.0, 0.0, field / sy), sys.items[-1].index)
                return {k: v[0] for k, v in a.items()}
            return self.probe(
                sys,
                0.0,
                -span * slope if sys.finite_object else 0.0,
                -sys.object_thickness if sys.finite_object else ep,
                0.0,
                slope,
                -1,
            )

        field = 0.01
        for _ in range(10):
            a = shoot(field)
            b = shoot(-field) if paired else None
            cosine = sum(a[n] * b[n] for n in "lmn") if paired else 1 - 2 * (a["l"] ** 2 + a["m"] ** 2)
            if cosine.real[0] >= 0.9999:
                break
            field *= 0.1
        if 0 < maximum < field:
            a = shoot(maximum)
            b = shoot(-maximum) if paired else None
        if paired:
            matrix = np.stack([np.stack([a[n], -b[n]]) for n in "lmn"])
            delta = np.stack([b[n] - a[n] for n in "xyz"])
            A = matrix[:, :, 0].real
            pinv = np.linalg.pinv(A)
            pos = pinv @ delta[:, 0].real
            dA = tangent(matrix)
            residual = delta[:, 0].real - A @ pos
            dpos = pinv @ (tangent(delta) - np.einsum("ijp,j->ip", dA, pos))
            dpos += pinv @ pinv.T @ np.einsum("ijp,i->jp", dA, residual)
            positive = a["z"] + seeded(pos[0], dpos[0]) * a["n"]
            negative = b["z"] + seeded(pos[1], dpos[1]) * b["n"]
            projection = a["n"] * sum(a[n] * b[n] for n in "lmn")
            result = skew_exit_position(positive, negative, projection, b["n"])
        else:
            result = a["z"] - a["y"] * a["n"] / a["m"]
        if not np.isclose(result[0].real, sys.exit_pupil()[0], rtol=1e-10, atol=1e-10):
            raise NotImplementedError
        self.cache["exit"] = result
        return result

    def exit_paraxial(self):
        sys = self.system
        values = [v.value(sys) for v in self.variables]
        thick = np.zeros((len(sys.items), len(values)))
        for j, v in enumerate(self.variables):
            if v.field == "thickness":
                thick[v.item, j] = 1.0
        items = adtrace._dual_items(sys, self.variables, values, thick)[sys.stop :]

        def path(h, u):
            row = paraxial_rays(items, h, u, sys.n_before(sys.stop))[-1]
            return [
                seeded(v.v, self.project(v.d))
                if hasattr(v, "d") and v.d.size
                else seeded(getattr(v, "v", v), self.zero)
                for v in row
            ]

        return path(1.0, 0.0), path(0.0, 1.0)

    def parabasal_slopes(self, sys, items, height, real_surfaces):
        from rtc.system import _paraxial_slope

        n = len(self.variables)
        thickness = np.zeros((len(items), n))
        for j, variable in enumerate(self.variables):
            if variable.field == "thickness":
                thickness[variable.item, j] = 1.0
        packed, _ = adtrace._tangent_system(sys, self.variables, thickness, 0)
        ptr, columns, fields, scales = adtrace._links(sys, self.variables)
        seed = np.zeros((1, n + 6, 7))
        seed[0, n:, :6] = np.eye(6)
        point = np.stack([seeded(v, self.zero) for v in (0.0, height, 0.0)])
        direction = np.stack([seeded(v, self.zero) for v in (0.0, 0.0, 1.0)])
        before = sys.n_before(0)
        for k, it in enumerate(items[:-1]):
            frame = geometry.inverse_pose(sys.items[k].relative_pose)[:3]
            if packed.pose_derivatives is not None:
                partials = self.project(np.moveaxis(packed.pose_derivatives[k], 0, -1))
                frame = seeded(frame, partials)
            else:
                frame = seeded(frame, np.zeros((*frame.shape, len(self.zero))))
                if k:
                    frame[2, 3] -= 1j * EPS * self.cell(items[k - 1].index, "thickness")
            rotation = frame[:, :3]
            point = np.einsum("ijk,jk->ik", rotation, point) + frame[:, 3]
            direction = np.einsum("ijk,jk->ik", rotation, direction)
            if it.type == "ABCDSURF" or (real_surfaces and getattr(it.shape, "real_paraxial_step", False)):
                local = packed.local_surface(k, diffraction=getattr(it.shape, "paraxial_diffraction", True))
                select = slice(ptr[k], ptr[k + 1])
                links = (np.array([0, ptr[k + 1] - ptr[k]]), columns[select], fields[select], scales[select])
                launch = np.vstack((point, direction / np.sqrt((direction**2).sum(axis=0))))
                ray, error, _, derivative = kernel.trace(
                    local,
                    *launch[:3, 0].real,
                    launch[3:, 0].real,
                    kernel.Tangents(seed, np.zeros((1, n + 6)), *links, np.array([0])),
                )
                if error[0]:
                    raise NotImplementedError
                jac = derivative[0, 0, :, :6].T
                state = seeded(ray[0, 0, :6], self.project(jac[:, :n]) + jac[:, n:] @ tangent(launch))
                point = state[:3]
                direction = state[3:] / state[5]
            else:
                direction = direction / direction[2]
                point = point - point[2] * direction
                for j, axis in enumerate(("x", "y")):
                    bend = self.to_design(_paraxial_slope(it, 1.0, 0.0, before, axis))
                    direction[j] = self.to_design(before / it.n_after) * direction[j] + bend * point[j]
            before = it.n_after
        return direction[:2]

    def first_order(self, op, wave, surf):
        from rtc.system import AXIAL_PUPIL_PROBE_TYPES

        sys = self.backend._system(wave)
        items, ep, radius = self.pupil()
        if op == "ENPP":
            return ep
        if op == "EPDI":
            return 2 * radius
        if op == "EXPP":
            return self.exit_position()
        idx = adtrace.index_derivatives(sys, self.variables)
        indices = seeded([it.n_after for it in sys.items], self.project(idx))
        if op == "INDX":
            k = self.indices[self.backend._index(surf)] if surf else None
            return 1.0 if k is None else indices[k] * np.sign(indices[k].real)
        if op in ("PIMH", "PMAG", "AMAG", "LINV", "OBSN", "ISNA"):
            marginal = self.paraxial(False, wave=wave)
            chief = self.paraxial(True, wave=wave)
            h, _, u = marginal[-1]
            hc, _, uc = chief[-1]
            height = hc - h * uc / u
            t = sys.object_thickness if sys.finite_object else 1e10
            if op == "PIMH":
                return height
            if op == "PMAG":
                obj = chief[0][0] - t * chief[0][1]
                return height / obj if sys.finite_object and obj.real[0] != 0 else 0.0
            if op == "AMAG":
                return uc / chief[0][1]
            if op == "LINV":
                n = indices[sys.stop - 1] if sys.stop else sys.n_before(0)
                return n * marginal[sys.stop][0] * chief[sys.stop][1]
            if op == "OBSN":
                return sys.n_before(0) * radius * np.sign(radius.real) / np.sqrt(radius**2 + (ep + t) ** 2)
            uy = u * (1 - sys.vignetting_factors(0.0, 0.0).ravel()[3])
            a = indices[-2] * uy
            return np.sign(a.real) * a / np.sqrt(1 + uy * uy)
        if op in ("PETZ", "PETC"):
            if not any(x or y for x, y, _ in sys.lens.fields):
                return 0.0
            power = 0.0
            for k, it in enumerate(items[:-1]):
                if it.type != "PARAXIAL":
                    c = it.shape.petzval_curvature()
                    cv = seeded(c.v, self.project(c.d)) if hasattr(c, "d") and c.d.size else getattr(c, "v", c)
                    before = indices[k - 1] if k else 1.0
                    power += cv * (1 / before - 1 / indices[k])
            curvature = -indices[-1] * np.sign(indices[-1].real) * power
            return curvature if op == "PETC" or curvature.real[0] == 0 else 1 / curvature
        nimage = np.sign(indices[-2].real) * indices[-2]
        if op == "WFNO":
            a = self.at(
                self.trace(sys, [0.0, 0.0, 0.0, 1.0, -1.0], [0.0, 1.0, -1.0, 0.0, 0.0], 0.0, 0.0), sys.items[-2].index
            )
            d = np.stack([a[n] for n in "lmn"], axis=-1)
            cross = np.cross(d[1:], d[0])
            na2 = (cross * cross).sum(axis=-1).mean(axis=0) * nimage * nimage
            return 10000.0 if na2.real[0] <= 0.25 / 10000**2 else 0.5 / np.sqrt(na2)
        if op in ("EFFL", "ISFN"):
            if sys.has_pose or any(
                getattr(it.shape, n, False) for it in sys.items for n in ("analytic_paraxial", "real_paraxial_step")
            ):
                _, thickness, _ = self.reference()
                local_items = adtrace._dual_items(
                    sys, self.variables, [v.value(sys) for v in self.variables], thickness
                )
                mixed = not sys.has_pose and any(getattr(it.shape, "real_paraxial_step", False) for it in sys.items)
                if sys.consider_breaks or mixed:
                    from rtc.firstorder import PARABASAL

                    if sys.lens.aperture_type == "EPD":
                        h = sys.lens.aperture_value * PARABASAL
                    elif sys.lens.aperture_type in ("FLOA", "FNO"):
                        h = 0.1
                    else:
                        raise NotImplementedError
                    for attempt in range(10):
                        ux, slope = self.parabasal_slopes(sys, local_items, h, mixed)
                        if (
                            abs(slope.real[0]) <= 0.2 * np.sqrt(1.0 + ux.real[0] ** 2 + slope.real[0] ** 2)
                            or attempt == 9
                        ):
                            break
                        h *= 0.1
                else:
                    h = 1.0
                    slope = self.to_design(paraxial_rays(local_items, h, 0.0, sys.n_before(0))[-2][2])
            else:
                if not np.isclose(sys.pupil_radius(), radius.real[0], rtol=1e-13):
                    raise NotImplementedError
                h = 0.0002 * radius
                a = self.probe(sys, 0.0, h, 0.0, 0.0, 0.0, -2)
                slope = a["m"] / (np.sign(a["n"].real) * a["n"])
            f = -h * sys.items[-2].sign / (slope * nimage)
            return f if op == "EFFL" else f / (2 * radius)
        z = self.exit_position()
        if sys.posed_exit_probe:
            image = sys.items[-1].index
            rays = self.at(self.trace(sys, [0., 0.], [0., .001], 0., 0., surfaces=[image]), image)
            t = (z - rays["z"]) / rays["n"]
            x, y = rays["x"] + t * rays["l"], rays["y"] + t * rays["m"]
            return 2000. * np.sqrt((x[1] - x[0])**2 + (y[1] - y[0])**2)
        if all(it.type in AXIAL_PUPIL_PROBE_TYPES for it in sys.items) and not sys.has_pose:
            if sys.lens.ray_aiming:
                a = self.aimed_probe(0.0, 0.001, 0.0, ep, radius)
            elif sys.lens.aperture_type == "CONE":
                raise NotImplementedError
            elif sys.finite_object:
                a = self.probe(
                    sys, 0.0, 0.0, -sys.object_thickness, 0.0, 0.001 * radius / (ep + sys.object_thickness), -1
                )
            else:
                a = self.probe(sys, 0.0, 0.001 * radius, ep, 0.0, 0.0, -1)
            height = a["y"] + (z - a["z"]) * a["m"] / a["n"]
            return height * np.sign(height.real) * 2000.0
        if not sys.lens.ray_aiming or sys.lens.aperture_type == "FLOA":
            a, b = self.exit_paraxial()
            mag = a[0] - a[2] * b[0] / b[2]
            if sys.lens.aperture_type == "FLOA":
                stop = sys.items[sys.stop]
                h = seeded(stop.semi, self.cell(stop.index, "semi_diameter"))
            else:
                h = self.paraxial(False)[sys.stop][0]
            return 2 * h * np.sign(h.real) * mag * np.sign(mag.real)
        raise NotImplementedError

    def batch(self, segment):
        primary = self.system.lens.primary_wave
        surfaces = {self.system.items[-1].index}
        if segment.wavefront:
            surfaces.add(self.system.items[0].index)
        for row in self.problem.rows[segment.lo : segment.hi]:
            if row.type in RAY or row.type.startswith("RAG") or row.type in ("REAR", "RANG"):
                surfaces.add(self.backend._index(row.int1))
        blocks = {
            w: self.trace(self.backend._system(w), *batch, surfaces=list(surfaces))
            for w, batch in segment.batches.items()
        }
        images = {w: self.at(block, self.system.items[-1].index) for w, block in blocks.items()}
        references = {}
        entries = {}
        for key, pupil in segment.pupils.items():
            w, hx, hy = key
            ref = references.get((hx, hy))
            if ref is None:
                primary_pupil = segment.pupils.get((primary, hx, hy))
                if primary_pupil:
                    ref = {n: a[primary_pupil["rays"].start] for n, a in images[primary].items()}
                else:
                    block = self.trace(self.system, 0.0, 0.0, hx, hy)
                    ref = {n: a[0] for n, a in self.at(block, self.system.items[-1].index).items()}
                references[hx, hy] = ref
            sl = pupil["rays"]
            entries[key] = {
                **{n: a[sl] for n, a in images[w].items()},
                **pupil,
                "ref": ref,
                "ok": blocks[w].error[sl] == 0,
            }
        if segment.wavefront:
            try:
                z = self.exit_position()
            except DERIVATIVE_UNAVAILABLE:
                return entries, blocks
            for key in segment.wavefront:
                w, hx, hy = key
                sys = self.backend._system(w)
                if sys.lens.field_type not in ("ANGLE", "OP1", "OP4"):
                    continue
                entry = entries[key]
                first = self.at(blocks[w], sys.items[0].index)
                xyz = [first[n][entry["rays"]] for n in "xyz"]
                if sys.has_pose:
                    pose = self.frame(sys, sys.items[0].index)
                    xyz = [sum(pose[i, j] * xyz[j] for j in range(3)) + pose[i, 3] for i in range(3)]
                if sys.finite_object:
                    if sys.lens.field_type == "OP1":
                        ox, oy = sys.object_point(hx, hy)
                    else:
                        _, ep, _ = self.pupil()
                        fx, fy = sys.field_slopes(hx, hy)
                        ox, oy = (-f * (ep + sys.object_thickness) for f in (fx, fy))
                    xyz = [xyz[0] - ox, xyz[1] - oy, xyz[2] + sys.object_thickness]
                    incoming = np.sign(xyz[2].real) * np.sqrt(sum(v * v for v in xyz))
                else:
                    fx, fy = sys.field_slopes(hx, hy)
                    incoming = (xyz[0] * fx + xyz[1] * fy + xyz[2]) / np.sqrt(1 + fx * fx + fy * fy)
                ref = entry["ref"]
                sign = sys.items[-1].sign
                radius = z / (ref["n"] * sign)
                diff = [entry[n] - ref[n] for n in "xyz"]
                direction = [entry[n] * sign for n in "lmn"]
                if sys.lens.afocal_unit:
                    normal = [ref[n] * sign for n in "lmn"]
                    distance = (radius - sum(v * u for v, u in zip(diff, normal))) / sum(
                        v * u for v, u in zip(direction, normal)
                    )
                else:
                    b = -sum(v * u for v, u in zip(diff, direction))
                    distance = b + np.sign(radius.real) * np.sqrt(b * b - sum(v * v for v in diff) + radius * radius)
                nimage = seeded(sys.items[-1].n_after, self.project(adtrace.index_derivatives(sys, self.variables)[-1]))
                path = -(
                    entry["opl"]
                    + entry["phase"]
                    + abs(sys.n_before(0)) * incoming
                    + np.sign(nimage.real) * nimage * distance
                )
                entry["opd"] = (path - path[0]) / (sys.wavelength * 1e-3)
        return entries, blocks


def group_values(rows, group, lookup, key_of):
    first = rows[group[0]]
    kind = first.type
    keys = [key_of(rows[i]) for i in group]
    entries = [lookup[k] for k in keys]
    indices = [entry["index"][tuple(rows[i].data[2:4])] for entry, i in zip(entries, group)]
    good = np.array([entry["ok"][j] for entry, j in zip(entries, indices)])
    w = np.array([max(rows[i].weight, 0.0) for i in group]) * good
    if not w.any():
        w = good.astype(float)
    w /= w.sum()

    def column(name):
        return np.stack([entry[name][j] for entry, j in zip(entries, indices)])

    def mean(a):
        return np.sum(w[good, None] * a[good], axis=0)

    px = np.array([rows[i].data[2] for i in group])
    mirrored = px.any() and ((px >= 0).all() or (px <= 0).all())
    axial = first.data[:2] == [0.0, 0.0]
    if kind in merit.SPOT_GROUPS:
        x, y = (column(n) for n in ("lm" if kind in merit.ANGULAR_GROUPS else "xy"))
        if not (first.data[0] == 0.0 if kind in merit.ANGULAR_GROUPS else mirrored):
            x -= mean(x)
        if not (mirrored and axial):
            y -= mean(y)
        if kind in ("TRAC", "ANAC"):
            quantity = np.sqrt(x * x + y * y)
        else:
            quantity = np.stack([x[j] if rows[i].type.endswith("X") else y[j] for j, i in enumerate(group)])
    else:
        if any("opd" not in e for e in entries):
            raise NotImplementedError
        quantity = column("opd")
        if kind == "OPDM":
            quantity -= mean(quantity)
        else:
            waves = np.array([k[0] for k in keys])
            for wave in set(waves):
                within = waves == wave
                mask = within & good
                if mask.any():
                    weight = w[mask] if w[mask].any() else None
                    quantity[within] -= np.average(quantity[mask], weights=weight, axis=0)
            columns = [] if mirrored and axial else ["m"] if mirrored else ["l", "m"]
            if columns:
                directions = np.stack([column(n) - mean(column(n)) for n in columns], axis=1)
                valid = directions[good]
                normal = np.einsum("n,nip,njp->pij", w[good], valid, valid)
                rhs = np.einsum("n,nip,np->pi", w[good], valid, quantity[good])
                if np.linalg.matrix_rank(normal[0].real) != len(columns):
                    raise NotImplementedError
                slopes = np.linalg.solve(normal, rhs[..., None])[..., 0]
                quantity -= np.einsum("nip,pi->np", directions, slopes)
    return dict(zip(group, tangent(quantity)))


def segment_gradients(p, segment, base, raw, components):
    from rtc.analysis import ray_operands
    from saos.backend import rtc_ray_jacobian
    problem = p.problem
    rows, key_of = problem.rows, problem.evaluator._key
    try:
        entries, blocks = p.batch(segment)
    except DERIVATIVE_UNAVAILABLE:
        entries, blocks = {}, {}
    groups, first_order = {}, {}
    # TRAE 用前一个 TRAD 的 y 分量（段内没有 TRAD 时为零）；那个 TRAD 没有解析导数时 TRAE 一并改用差分
    trad_y = p.zero
    for i in range(segment.lo, segment.hi):
        r = rows[i]
        op = r.type
        if op == "TRAD":
            trad_y = None
        if base.row_values[i] is None:
            continue
        try:
            if op in merit.INERT or op == "CONS":
                grad = p.zero
            elif op in merit.BOUNDARY:
                how, direction = merit.BOUNDARY[op]
                grad = p.zero.copy()
                for j, (label, value) in enumerate(base.actual.get(i, [])):
                    if how in ("OPVA", "ABSO"):
                        d = raw[r.int1 - 1]
                        if how == "ABSO":
                            d = np.sign(base.row_values[r.int1-1])*d
                    elif how == "MCOV":
                        d = p.mce_cell(label)
                    elif op in ray_operands.BOUNDS:
                        d = rtc_ray_jacobian.gradient(p, r, surface=int(label.split()[-1]))
                    elif label.startswith("surface "):
                        d = p.component(how, int(label.split()[-1]), r)
                    else:
                        raise NotImplementedError
                    components[i, j] = d
                    if value < r.target if direction == ">" else value > r.target:
                        grad += d
            elif op == "MCOV":
                label, _ = problem.evaluator._mce(r)
                grad = p.mce_cell(label)
            elif op in merit.LENS_DATA or op in ("ETVA", "TTVA", "DMVA", "SSAG"):
                grad = p.component(op, r.int1, r)
            elif op in merit.ARITHMETIC:
                value = merit.rtc_math.evaluate(r, base.row_values,
                                                lambda j: seeded(base.row_values[j], raw[j]))
                grad = tangent(value)
            elif (op in ray_operands.HIT or op in ray_operands.FAN or op in ray_operands.NORMAL
                  or op in ("PLEN", "WLEN", "MXAI", "MNAI")):
                grad = rtc_ray_jacobian.gradient(p, r)
            elif op in ("GPRX", "GPRY", "GPSX", "GPSY", "GAOI", "GPIM"):
                from .rtc_ghost_jacobian import ghost_gradient

                grad = ghost_gradient(p, r)
            elif op == "TTHI":
                lo, hi = sorted([r.int1, r.int2])
                grad = sum((p.cell(k, "thickness") for k in range(lo, hi + 1)), p.zero)
            elif op == "TOTR":
                vertices = [it.vertex_z for it in p.system.items]
                hi, lo = np.argmax(vertices), np.argmin(vertices)
                grad = sum(
                    (p.cell(it.index, "thickness") for it in p.system.items[min(lo, hi) : max(lo, hi)]), p.zero
                ) * np.sign(hi - lo)
            elif op in ("PARY", "PATY"):
                wave = r.int2 or p.system.lens.primary_wave
                sys = p.backend._system(wave)
                k = p.indices[p.backend._index(r.int1)]
                if sys.consider_breaks or any(getattr(it.shape, "real_paraxial_operand", False) for it in sys.items[:k + 1]):
                    continue
                coord = p.backend._field_fraction(sys, r.data[1])
                col = 0 if op == "PARY" else 2
                grad = tangent(
                    r.data[3] * p.paraxial(False, coord, wave)[k][col] + p.paraxial(True, coord, wave)[k][col]
                )
            elif op in (
                "ENPP",
                "EPDI",
                "EXPP",
                "EXPD",
                "EFFL",
                "ISFN",
                "PETZ",
                "PETC",
                "WFNO",
                "INDX",
                "PIMH",
                "PMAG",
                "AMAG",
                "LINV",
                "OBSN",
                "ISNA",
            ):
                wave = (
                    (r.int2 or p.system.lens.primary_wave)
                    if op in ("EFFL", "PETZ", "PETC", "INDX", "PIMH", "PMAG", "AMAG", "LINV")
                    else p.system.lens.primary_wave
                )
                key = (op, wave, r.int1 if op == "INDX" else 0)
                if key not in first_order:
                    first_order[key] = p.first_order(op, wave, r.int1)
                grad = tangent(first_order[key])
            elif op == "TRAE":
                if trad_y is None:
                    continue
                grad = trad_y
            elif op in merit.ABERRATIONS or op in RAY or op.startswith("RAG") or op in ("REAR", "RANG", "TRAD"):
                key = key_of(r)
                if key not in entries:
                    continue
                e = entries[key]
                j = e["index"][tuple(r.data[2:4])]
                if op in merit.GROUP_ABERRATIONS:
                    if i not in groups:
                        groups.update(group_values(rows, segment.groups[i], entries, key_of))
                    grad = groups[i]
                elif op == "OPDC":
                    if "opd" not in e:
                        continue
                    grad = tangent(e["opd"][j])
                elif op in RAY or op.startswith("RAG") or op in ("REAR", "RANG"):
                    a = p.at(blocks[key[0]], p.backend._index(r.int1))
                    j += e["rays"].start
                    if op.startswith("RAG"):
                        sys = p.backend._system(key[0])
                        frame = p.frame(sys, p.backend._index(r.int1), sys.lens.global_reference)
                        pos = op[-1] in "XYZ"
                        component = ("XYZ" if pos else "ABC").index(op[-1])
                        v = sum(frame[component, k] * a[n][j] for k, n in enumerate("xyz" if pos else "lmn"))
                        if pos:
                            v += frame[component, 3]
                    elif op == "RANG":
                        rad = np.sqrt(a["l"][j] ** 2 + a["m"][j] ** 2)
                        dz = a["n"][j]
                        v = seeded(np.arctan2(rad.real, dz.real), dz.real * tangent(rad) - rad.real * tangent(dz))
                    else:
                        v = np.sqrt(a["x"][j] ** 2 + a["y"][j] ** 2) if op == "REAR" else a[RAY[op]][j]
                    grad = tangent(v)
                else:
                    x, y = (e[n][j] - e["ref"][n] for n in ("lm" if op.startswith("AN") else "xy"))
                    grad = tangent(np.sqrt(x * x + y * y) if op.endswith("R") else x if op.endswith(("X", "D")) else y)
                    if op == "TRAD":
                        trad_y = tangent(y)
            else:
                continue
            raw[i] = grad
        except DERIVATIVE_UNAVAILABLE:
            continue
    raw[segment.lo : segment.hi, p.unsupported] = np.nan
    for (i, j), v in list(components.items()):
        if segment.lo <= i < segment.hi:
            components[i, j] = np.where(p.unsupported, np.nan, v)


def gradients(problem, base, raw, G):
    if problem.evaluator.stateful:
        return
    backend = problem.backend
    start = backend.config
    components = {}
    try:
        for segment in problem.evaluator.segments:
            if segment.lo < segment.hi:
                try:
                    prescription = Prescription(problem)
                    segment_gradients(prescription, segment, base, raw, components)
                except DERIVATIVE_UNAVAILABLE:
                    pass
            if segment.hi < len(problem.rows):
                raw[segment.hi] = 0.0
                backend.select_configuration(problem.rows[segment.hi].int1)
    finally:
        backend.select_configuration(start)
    cursor = 0
    for i, row in enumerate(problem.rows):
        if row.weight > 0 and row.type in merit.BOUNDARY:
            sign = 1 if merit.BOUNDARY[row.type][1] == ">" else -1
            for j in range(len(base.actual.get(i, []))):
                if (i, j) in components:
                    G[cursor] = sign * components[i, j]
                cursor += 1
    for j, bounds in enumerate(problem.bounds):
        if bounds:
            G[cursor : cursor + 2] = 0.0
            G[cursor : cursor + 2, j] = [1.0, -1.0]
            cursor += 2
