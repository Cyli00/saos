"""序列面光线的方向、法线、分段光程和归一化瞳坐标上的光线扇斜率。"""

from functools import partial

import numpy as np

from .. import kernel
from ..psf import _incoming_path
from ..registry import register
from ..trace import launched, trace
from .sampling import field_xy, numbers, reaches

HIT = ("RAEN", "RAIN", "RENA", "RENB", "RENC", "RETX", "RETY", "HHCN", "OPTH")
FAN = ("DXDX", "DXDY", "DYDX", "DYDY")
NORMAL = ("NORX", "NORY", "NORZ", "NORD")
BOUNDS = {"MNRE": ">", "MNRI": ">", "MXRE": "<", "MXRI": "<"}
PUPIL_STEP = .001


def _surface(system, surface):
    for k, item in enumerate(system.items):
        if item.index == surface:
            return k
    raise ValueError(f"surface {surface} is outside the sequential prescription")


def _normal(item, x, y):
    z, zx, zy = item.shape.sag(np.atleast_1d(x), np.atleast_1d(y))
    normal = np.column_stack((zx, zy, -np.ones_like(zx)))
    return z, normal / np.linalg.norm(normal, axis=1, keepdims=True)


def _bundle(system, hx, hy, px, py):
    px, py, hx, hy = np.broadcast_arrays(*map(np.atleast_1d, (px, py, hx, hy)))
    start = launched(system, *system.vignetted_pupil(px, py, hx, hy), hx, hy, None)
    return trace(system, px, py, hx, hy, start=start), start[3]


def _cosine(system, k, block, launch_direction, normal, incoming):
    if incoming:
        direction = (np.column_stack([a[:, k-1] for a in (block.l, block.m, block.n)])
                     if k else launch_direction)
        if system.items[k].type != "COORDBRK":
            direction = direction @ system.items[k].relative_pose[:3, :3]
    else:
        direction = np.column_stack([a[:, k] for a in (block.l, block.m, block.n)])
    return np.clip(np.abs(np.sum(direction * normal, axis=1)), 0., 1.)


def _hit(request, name):
    system = request.system((request.int2 or 1) if name in ("RAIN", "RAEN") else request.int2)
    hx, hy, px, py = request.data[:4]
    obj = request.int1 == 0
    k = _surface(system, request.int1 or 1)
    item = system.items[k]
    if obj and name == "OPTH":
        return 0.
    rays, direction = _bundle(system, hx, hy, [px, 0.] if name == "OPTH" else px,
                              [py, 0.] if name == "OPTH" else py)
    if not reaches(rays, item.index, False)[0]:
        return 0.
    if name == "OPTH":
        incoming = _incoming_path(system, rays, hx, hy)
        return (incoming[0] - (0. if system.finite_object else incoming[1])
                + rays.opl[0, k] + rays.phase[0, k])
    if name in ("RETX", "RETY"):
        axis = int(name == "RETY")
        return direction[0, axis]/direction[0, 2] if obj else (rays.l, rays.m)[axis][0, k]/rays.n[0, k]
    z, normal = _normal(item, rays.x[:, k], rays.y[:, k])
    if name.startswith("REN"):
        return normal[0, "ABC".index(name[-1])]
    if name == "HHCN":
        return float(not np.isclose(rays.z[0, k], z[0], rtol=1e-10, atol=1e-10))
    return _cosine(system, k, rays, direction, normal, name == "RAIN")[0]


def _fan(request, name):
    system = request.system(request.int2)
    if system.lens.afocal_unit:
        raise NotImplementedError("afocal ray fan derivative units have not been reconciled")
    hx, hy, px, py = request.data[:4]
    offsets = np.array([-PUPIL_STEP, PUPIL_STEP])
    if name[-1] == "X":
        px = px + offsets
    else:
        py = py + offsets
    block = trace(system, px, py, hx, hy)
    if np.any(block.error):
        return 0.
    coord = block.x if name[1] == "X" else block.y
    return (coord[1, -1] - coord[0, -1]) / (2 * PUPIL_STEP)


def path_span(first, last):
    """PLEN 的零终面指首个实面；首面号最多取终面减一，零号包含物方光程。"""
    if min(first, last) < 0:
        raise ValueError("negative PLEN surface number")
    last = max(last, 1)
    return min(first, last - 1), last


def _plen(request):
    system = request.system()
    first, last = path_span(request.int1, request.int2)
    hx, hy, px, py = request.data[:4]
    rays = trace(system, [px, 0.] if not first else px, [py, 0.] if not first else py, hx, hy)
    if not reaches(rays, last, False)[0]:
        return 0.
    path = rays.opl[0] + rays.phase[0]
    if first:
        return path[_surface(system, last)] - path[_surface(system, first)]
    incoming = _incoming_path(system, rays, hx, hy)
    return path[_surface(system, last)] + incoming[0] - (0. if system.finite_object else incoming[1])


def _surface_normal(request, name):
    system = request.system()
    k = _surface(system, request.int1)
    item = system.items[k]
    x, y, glob = request.data[:3]
    z, normal = _normal(item, x, y)
    normal = normal[0]
    if name != "NORD":
        if glob:
            rotation, _ = system.global_matrix(item.index)
            normal = rotation @ normal
        return normal["XYZ".index(name[-1])]
    if k + 1 == len(system.items):
        raise ValueError("the image has no following surface")
    frame = system.items[k+1].relative_pose
    start = (np.array([x, y, z[0]]) - frame[:3, 3]) @ frame[:3, :3]
    direction = -normal @ frame[:3, :3]
    local = system.packed().local_surface(k+1)
    hit, error, _, _ = kernel.trace(local, *start, direction)
    if error[0]:
        raise ValueError("the surface normal misses the next surface")
    return (hit[0, 0, :3] - start) @ direction


def _wave(request):
    return request.lens.active_wavelengths[request.wave(request.int2 or 1)-1][0]


def angle_bounds(system, name, first, last, data):
    """给出被约束的每面实角度（度），用于按 MFE 行的 Target 计算越界量。"""
    hx, hy, px, py = data[:4]
    rays, direction = _bundle(system, hx, hy, px, py)
    first = _surface(system, first or 1)
    last = _surface(system, last or system.items[-1].index)
    if first > last:
        raise ValueError("first surface exceeds last surface")
    found = []
    for k in range(first, last + 1):
        item = system.items[k]
        if not reaches(rays, item.index, False)[0]:
            raise ValueError(f"boundary ray misses surface {item.index}")
        _, normal = _normal(item, rays.x[:, k], rays.y[:, k])
        cosine = _cosine(system, k, rays, direction, normal, name.endswith("I"))
        found.append((item.index, np.degrees(np.arccos(cosine[0]))))
    return found


def _bound(request, name):
    wave = request.data[4]
    if not wave.is_integer():
        raise ValueError("wavelength number must be an integer")
    found = angle_bounds(request.system(int(wave)), name, request.int1, request.int2, request.data)
    return sum(v for _, v in found) if name.startswith("MX") else 0.


def extreme_angle(request, name):
    """返回入射角极值及对应的边缘光线、视场、波长、面号。"""
    field, symmetry, selector = request.data[:3]
    if not field.is_integer() or symmetry not in (0, 1, 2) or selector not in range(5):
        raise ValueError("invalid incidence-angle field, symmetry or data selector")
    best = [180. if name == "MNAI" else 0., 0, 0, 0, 0]
    px, py = np.array([0., 0., 0., 1., -1.]), np.array([0., 1., -1., 0., 0.])
    sample = [0, 1, 2, 3, 4] if symmetry == 0 else ([0, 1, 2] if symmetry == 1 else [0, 3, 4])
    for wave in numbers(request.int2, len(request.lens.active_wavelengths), "wave"):
        system = request.system(wave)
        surfaces = (range(len(system.items)) if request.int1 == 0 else (_surface(system, request.int1),))
        for f in numbers(int(field), len(request.lens.fields), "field"):
            hx, hy = field_xy(system, f)
            rays, direction = _bundle(system, hx, hy, px[sample], py[sample])
            for k in surfaces:
                item = system.items[k]
                _, normal = _normal(item, rays.x[:, k], rays.y[:, k])
                angles = np.degrees(np.arccos(_cosine(system, k, rays, direction, normal, True)))
                for j in np.flatnonzero(reaches(rays, item.index, False)):
                    if (angles[j] < best[0] if name == "MNAI" else angles[j] > best[0]):
                        best = [angles[j], sample[j], f, wave, item.index]
    return best


def _extreme(request, name):
    return extreme_angle(request, name)[int(request.data[2])]


for _names, _func, _summary in ((HIT, _hit, "指定面和波长的实光线量；Data1–4 为 Hx、Hy、Px、Py"),
                                (FAN, _fan, "像面横向像差对归一化瞳坐标的导数；Int2 波长"),
                                (NORMAL, _surface_normal, "面上指定 X、Y 位置的法线数据")):
    for _name in _names:
        register(_name, summary=_summary, reconciled=_name not in FAN)(partial(_func, name=_name))
register("PLEN", summary="主波长光线在两序列面间的光程，含面相位", reconciled=True)(_plen)
register("WLEN", summary="Int2 波长编号对应的微米数，0 取第一波长", reconciled=True)(_wave)
for _name in BOUNDS:
    register(_name, summary="指定光线在两面之间每面的入射或出射角边界（度）", reconciled=True)(partial(_bound, name=_name))
for _name in ("MNAI", "MXAI"):
    register(_name, summary="所选面、视场、波长的主光线与边缘光线入射角极值", reconciled=True)(partial(_extreme, name=_name))
