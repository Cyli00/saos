"""把鬼像展开系统各次经过同一原面的局部偏导投影回设计变量。"""

from copy import copy
from dataclasses import replace

import numpy as np

from rtc.analysis.ghost_rows import axial_compression, incidence_index, ray_path, strongest_ghost
from rtc.system import paraxial_rays
from .rtc_derivatives import tangent
from .rtc_ray_jacobian import surface_value


def _expanded(p, path):
    local = copy(p)
    local.system = path.system
    local.cache, local.cells = {}, {}
    local.variables, local.chain = [], []
    local.indices = {it.index: k for k, it in enumerate(path.system.items)}
    for (index, name), derivative in p.cells.items():
        if not np.any(derivative):
            continue
        if name in ("nd", "vd") or not (name in ("thickness", "curvature", "conic", "semi_diameter")
                                       or name.startswith(("par", "grid"))):
            raise NotImplementedError
        for k, original in enumerate(path.original):
            if name == "thickness":
                if k + 1 >= len(path.original):
                    continue
                following = path.original[k + 1]
                if following != original and min(following, original) == index:
                    local.add(k + 1, name, np.sign(following - original) * derivative)
            elif original == index:
                if p.system.items[index - 1].type == "COORDBRK" and name.startswith("par"):
                    raise NotImplementedError
                local.add(k + 1, name, derivative)
    return local


def _paraxial(local, row):
    system = local.system
    axis = int(row.type.endswith("Y"))
    hx, hy, px, py = row.data[:4]
    if any(getattr(it.shape, "real_paraxial_operand", False) for it in system.items):
        raise NotImplementedError
    items, ep, radius = local.pupil()
    _, _, vx, vy, angle = system.vignetting_factors(hx, hy).ravel()
    a = np.deg2rad(angle)
    ux, uy = px * (1 - vx), py * (1 - vy)
    pupil = (ux*np.cos(a) - uy*np.sin(a), ux*np.sin(a) + uy*np.cos(a))[axis] * radius
    if system.finite_object:
        span = system.object_thickness + ep
        if system.lens.field_type == "ANGLE":
            origin = -system.field_slopes(hx, hy)[axis] * span
        elif system.lens.field_type == "OP1":
            origin = system.object_point(hx, hy)[axis]
        else:
            raise NotImplementedError
        slope = (pupil - origin) / span
        height = origin + system.object_thickness * slope
    else:
        slope = system.field_slopes(hx, hy)[axis]
        height = pupil - slope * ep
    direction = "xy"[axis]
    a = paraxial_rays(items, 1., 0., system.n_before(0), direction)[-1][0]
    b = paraxial_rays(items, 0., 1., system.n_before(0), direction)[-1][0]
    return tangent(local.to_design(a)*height + local.to_design(b)*slope)


def ghost_gradient(p, row):
    if row.type == "GPIM":
        mode = int(row.data[0])
        path, value = strongest_ghost(p.system, row.int1, row.int2, mode)
        if path is None or value == 0.:
            return p.zero
        local = _expanded(p, path)
        if mode == 0:
            quotient = 1 / local.exit_position()
        else:
            height, incoming, outgoing = local.paraxial(False)[-1]
            if mode == 1:
                quotient = incoming / height
            else:
                quotient = local.pupil()[2] / (height + outgoing * local.exit_position())
        return np.sign(quotient.real) * tangent(quotient)
    path = ray_path(p.system, row.int1 or 2, row.int2 or 1)
    if path is None:
        return p.zero
    local = _expanded(p, path)
    if not local.variables:
        return p.zero
    if row.type.startswith("GPS"):
        return _paraxial(local, row)
    if row.type == "GAOI":
        if row.data[5]:
            hx, hy, px, py, selector, flag = row.data
            radius = 1. - axial_compression(path.system, hx, hy)
            row = replace(row, params=[row.int1, row.int2, hx, hy, px * radius, py * radius, selector, flag])
        index = incidence_index(path, int(row.data[4])) + 1
        return tangent(surface_value(local, row, "MXRI", index, p.system.lens.primary_wave, system=path.system))
    hx, hy, px, py = row.data[:4]
    image = local.system.items[-1].index
    block = local.trace(local.system, px, py, hx, hy, surfaces=[image])
    if block.error[0]:
        return p.zero
    return tangent(local.at(block, image)[row.type[-1].lower()][0])
