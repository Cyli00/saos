"""双反射鬼像操作数。光线量按生成的折返镜头求值，忽略光阑渐晕的标记。"""

import math
from functools import partial

import numpy as np

from .. import seidel
from ..polarization import propagate
from ..registry import register
from ..trace import launched, trace
from .cardinal import paraxial_ray
from .ghost import ghost_path, ghost_surfaces


def ray_path(system, first, second):
    """按评价函数的面号展开光路；原第二面为反射镜时，路径停在返程的首面。"""
    if any(i.type == "NONSEQCO" for i in system.items):
        raise NotImplementedError("ghost operands require a sequential lens")
    valid = ghost_surfaces(system)
    if first not in valid or not 1 <= second < first:
        return None
    if system.items[second-1].reflect:
        return ghost_path(system, first)
    return ghost_path(system, first, second) if second in valid else None


def _image_metric(system, mode):
    if mode == 0:
        distance = system.exit_pupil()[0]
        return abs(1 / distance) if distance else 0.
    height, incoming, outgoing = seidel.paraxial(system)[0][-1]
    if mode == 1:
        return abs(incoming/height) if height else 0.
    if system.has_pose:
        raise NotImplementedError("GPIM pupil magnification of a tilted or decentered ghost")
    distance = system.exit_pupil()[0]
    output = height + outgoing * distance
    return abs(system.pupil_radius() / output) if output else 0.


def strongest_ghost(nominal, first, second, mode):
    """返回 GPIM 所选的折返系统和操作数值，可用 −1 搜索全部候选面。"""
    if mode not in (0, 1, 2):
        raise ValueError("GPIM mode must be 0, 1 or 2")
    first = first or 2
    second = second or 1
    candidates = ghost_surfaces(nominal)
    seconds = [i.index for i in nominal.items if i.index in candidates or i.reflect]
    best, largest = None, 0.
    for a in candidates if first < 0 else (first,):
        for b in seconds if second < 0 else (second,):
            if path := ray_path(nominal, a, b):
                value = _image_metric(path.system, mode)
                if best is None or value > largest:
                    best, largest = path, value
    return best, largest


@register("GPIM", reconciled=True, summary="主波长双反射鬼瞳/像距或瞳倍率的倒数")
def _gpim(request):
    return strongest_ghost(request.system(), request.int1, request.int2, int(request.data[0]))[1]


def incidence_index(path, selector):
    """把 GAOI 的原面号或负的展开面号换成数组下标。"""
    n = len(path.system.items)
    if selector < 0:
        k = min(n, -selector)-1
    elif len(path.bounces) == 1:
        k = n-1
    else:
        final_turn = path.bounces[-1]
        second = path.original[final_turn-1]
        k = min(n-1, final_turn+max(0, selector-second))
    return k


def _aoi(path, rays, direction, selector):
    k = incidence_index(path, selector)
    item = path.system.items[k]
    if rays.error[0] and abs(rays.error[0]) <= item.index:
        return 0.
    d = np.reshape(direction, (-1, 3))[0] if not k else np.array([rays.l[0, k-1], rays.m[0, k-1], rays.n[0, k-1]])
    d = item.relative_pose[:3, :3].T @ d
    _, sx, sy = item.shape.sag(rays.x[:, k], rays.y[:, k])
    normal = np.array([-float(np.ravel(sx)[0]), -float(np.ravel(sy)[0]), 1.])
    return math.degrees(math.atan2(np.linalg.norm(np.cross(normal, d)), abs(normal @ d)))


def axial_compression(system, hx, hy):
    """求无遮挡圆瞳在轴上通过全部表面的原生量化压缩值。"""
    if (hx != 0. or hy != 0. or system.has_pose
            or not any(x == y == 0. for x, y, _ in system.lens.fields)
            or any(it.type not in ("STANDARD", "EVENASPH") or it.surface.aperture_code not in (0, 1)
                   or it.surface.ap_min or it.surface.ap_dx or it.surface.ap_dy for it in system.items)):
        raise NotImplementedError("auto-vignetting needs an axial field and centered unobscured circular apertures")
    system.lens.vignetting = []

    def passes(py):
        rays = trace(system, 0., py)
        return bool(rays.error[0] == rays.vig[0] == 0)

    if passes(1.):
        return 0.
    if not passes(0.):
        raise NotImplementedError("the axial ghost chief ray misses an aperture")
    # 真机轴上压缩量是 19 次二分后区间中点的 1.0001 倍。
    low, high = 0., 1.
    for _ in range(19):
        middle = (low + high) / 2.
        if passes(1. - middle):
            high = middle
        else:
            low = middle
    return min(1., 1.0001 * (low + high) / 2.)


def _ghost_ray(request, name):
    nominal = request.system()
    path = ray_path(nominal, request.int1 or 2, request.int2 or 1)
    if path is None:
        return 0.
    system = path.system
    hx, hy, px, py = request.data[:4]
    if name in ("GPSX", "GPSY"):
        return paraxial_ray(system, len(system.items), hx, hy, px, py)["PAR"+name[-1]]
    if name == "GAOI" and int(request.data[5]):
        radius = 1. - axial_compression(system, hx, hy)
        px, py = px * radius, py * radius
    start = launched(system, *system.vignetted_pupil(px, py, hx, hy), hx, hy, None)
    rays = trace(system, px, py, hx, hy, start=start)
    if name == "GAOI":
        return _aoi(path, rays, start[3], int(request.data[4]))
    if rays.error[0]:
        return 0.
    if name == "GPRT":
        return propagate(system, rays, start).intensity(unpolarized=True)[0]
    return (rays.x if name == "GPRX" else rays.y)[0, -1]


for _name in ("GAOI", "GPRT", "GPRX", "GPRY", "GPSX", "GPSY"):
    register(_name, reconciled=True, summary="生成的双反射镜头上的主波长光线量")(partial(_ghost_ray, name=_name))
