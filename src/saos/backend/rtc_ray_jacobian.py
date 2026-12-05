"""由实光线切向计算表面几何、光程及光线扇斜率的设计导数。"""

import numpy as np

from rtc.analysis import ray_operands as ray
from rtc.analysis.sampling import field_xy
from rtc.registry import Request
from .rtc_derivatives import seeded, tangent


def _shape(p, item, x, y):
    if item.type in ("COORDBRK", "PARAXIAL", "PARAX_XY"):
        return p.zero, p.zero, p.zero
    if item.type not in ("STANDARD", "EVENASPH"):
        raise NotImplementedError
    i = item.index
    c = seeded(item.surface.curvature, p.cell(i, "curvature"))
    conic = seeded(item.surface.conic, p.cell(i, "conic"))
    r2 = x*x + y*y
    root = np.sqrt(1 - (1 + conic)*c*c*r2)
    z, slope = c*r2 / (1 + root), c/root
    if item.type == "EVENASPH":
        for j in range(1, 9):
            coef = seeded(item.surface.params.get(j, 0.), p.cell(i, f"par{j}"))
            z = z + coef * r2**j
            slope = slope + 2*j*coef*r2**(j-1)
    return z, slope*x, slope*y


def _normal(p, item, x, y):
    z, zx, zy = _shape(p, item, x, y)
    length = np.sqrt(1 + zx*zx + zy*zy)
    return z, np.array([zx, zy, -np.ones_like(zx)]) / length


def _rotation(frame, vector):
    return np.einsum("ijk,jk->ik", frame[:, :3], vector)


def _frame_ray(p, system, block, hx, hy):
    first = system.items[0].index
    field = p.at(block, first)
    pose = p.frame(system, first)
    points = np.einsum("ijk,jrk->irk", pose[:, :3], [field[n] for n in "xyz"]) + pose[:, 3, None]
    if system.finite_object:
        if system.lens.field_type == "OP1":
            ox, oy = system.object_point(hx, hy)
        elif system.lens.field_type == "ANGLE":
            _, ep, _ = p.pupil()
            fx, fy = system.field_slopes(hx, hy)
            ox, oy = (-v*(ep + system.object_thickness) for v in (fx, fy))
        else:
            raise NotImplementedError
        points[0] -= ox
        points[1] -= oy
        points[2] += system.object_thickness
        dist = np.sign(points[2].real)*np.sqrt(np.sum(points**2, axis=0))
        return points[:, 0] / dist[0], dist[0]
    fx, fy = system.field_slopes(hx, hy)
    direction = np.array([fx, fy, 1.]) / np.sqrt(1 + fx*fx + fy*fy)
    if system.lens.ray_aiming:
        raise NotImplementedError
    ds = np.einsum("i,irk->rk", direction, points)
    return direction[:, None] + p.zero, ds[0] - ds[-1]


def _coordinates(p, system, row, wave, targets, *, chief=False, fan=False):
    hx, hy, px, py = row.data[:4]
    if fan:
        shift = np.array([-ray.PUPIL_STEP, ray.PUPIL_STEP])
        if row.type.endswith("X"):
            px = px + shift
        else:
            py = py + shift
    elif chief:
        px, py = [px, 0.], [py, 0.]
    key = ("ray-row", wave, hx, hy, tuple(np.atleast_1d(px)), tuple(np.atleast_1d(py)), tuple(targets))
    if key not in p.cache:
        p.cache[key] = p.trace(system, px, py, hx, hy, surfaces=targets)
    block = p.cache[key]
    if np.any((block.error != 0) & (np.abs(block.error) <= max(targets))):
        raise NotImplementedError
    return block


def surface_value(p, row, op, index, wave, *, system=None):
    system = p.backend._system(wave) if system is None else system
    k = p.indices[index]
    item = system.items[k]
    first = system.items[0].index
    prev = system.items[k-1].index if k else first
    targets = sorted({first, index, prev})
    block = _coordinates(p, system, row, wave, targets, chief=(op == "OPTH"))
    state = p.at(block, index)
    if op == "OPTH":
        if not row.int1:
            return p.zero
        _, incoming = _frame_ray(p, system, block, *row.data[:2])
        return state["opl"][0] + state["phase"][0] + abs(system.n_before(0))*incoming
    if op in ("RETX", "RETY"):
        if row.int1:
            return state["l" if op == "RETX" else "m"][0] / state["n"][0]
        direction, _ = _frame_ray(p, system, block, *row.data[:2])
        return direction[int(op == "RETY")]/direction[2]
    _, normal = _normal(p, item, state["x"][0], state["y"][0])
    if op.startswith("REN"):
        return normal["ABC".index(op[-1])]
    if op == "RAIN" or op.endswith("I"):
        if k:
            previous = p.at(block, prev)
            direction = np.array([previous[key][0] for key in "lmn"])
            frame = p.frame(system, index, prev)
        else:
            direction, _ = _frame_ray(p, system, block, *row.data[:2])
            frame = p.frame(system, index)
        if item.type != "COORDBRK":
            direction = _rotation(frame[:, :3].transpose(1, 0, 2), direction)
    else:
        direction = np.array([state[key][0] for key in "lmn"])
    dot = np.sum(direction*normal, axis=0)
    cosine = dot*np.sign(dot.real)
    if op in ("RAIN", "RAEN"):
        return cosine
    if np.any(cosine.real >= 1.):
        return p.zero
    return np.arccos(cosine)*(180./np.pi)


def _normal_value(p, row):
    k = p.indices[row.int1]
    item = p.system.items[k]
    x, y, glob = row.data[:3]
    z, normal = _normal(p, item, x, y)
    if row.type != "NORD":
        if glob:
            normal = _rotation(p.frame(p.system, item.index, p.system.lens.global_reference), normal)
        return normal["XYZ".index(row.type[-1])]
    following = p.system.items[k+1]
    frame = p.frame(p.system, following.index, item.index)
    rotation = frame[:, :3].transpose(1, 0, 2)
    origin = _rotation(rotation, np.array([x+p.zero, y+p.zero, z])-frame[:, 3])
    direction = _rotation(rotation, -normal)
    distance = p.backend.operand("NORD", item.index, 0, row.data)
    h = origin + distance*direction
    sag, gx, gy = _shape(p, following, h[0], h[1])
    divisor = (direction[2] - gx*direction[0] - gy*direction[1]).real
    if np.any(divisor == 0.):
        raise NotImplementedError
    return (sag - h[2]) / divisor


def gradient(p, row, *, surface=None):
    op = row.type
    if op in ("WLEN", "HHCN"):
        return p.zero
    if op in ray.NORMAL:
        return tangent(_normal_value(p, row))
    primary = p.system.lens.primary_wave
    if op in ray.BOUNDS:
        return tangent(surface_value(p, row, op, surface, int(row.data[4]) or primary))
    if op in ("MNAI", "MXAI"):
        if row.data[2]:
            return p.zero
        from .rtc import _Source
        from .rtc_merit import Row

        request = Request(_Source(p.backend), row.int1, row.int2, tuple(row.data))
        _, number, field, wave, index = ray.extreme_angle(request, op)
        if not index:
            return p.zero
        xy = field_xy(p.backend._system(wave), field)
        pupil = ((0., 0.), (0., 1.), (0., -1.), (1., 0.), (-1., 0.))[number]
        sample = Row(op, [index, wave, *xy, *pupil, 0., 0.])
        return tangent(surface_value(p, sample, "MXRI", index, wave))
    wave = row.int2 or (1 if op in ("RAEN", "RAIN") else primary)
    if op == "PLEN":
        first, last = ray.path_span(row.int1, row.int2)
        block = _coordinates(p, p.system, row, primary, [first or 1, last], chief=not first)
        b = p.at(block, last)
        if first:
            a = p.at(block, first)
            return tangent((b["opl"]+b["phase"]-a["opl"]-a["phase"])[0])
        _, incoming = _frame_ray(p, p.system, block, *row.data[:2])
        return tangent(b["opl"][0] + b["phase"][0] + abs(p.system.n_before(0))*incoming)
    if op in ray.FAN:
        system = p.backend._system(wave)
        image = system.items[-1].index
        block = _coordinates(p, system, row, wave, [image], fan=True)
        coord = p.at(block, image)[op[1].lower()]
        return tangent((coord[1]-coord[0]) / (2*ray.PUPIL_STEP))
    return tangent(surface_value(p, row, op, row.int1 or 1, wave))
