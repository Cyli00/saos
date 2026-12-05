"""序列镜头的单、双反射鬼像。反射次序和面号均指原镜头，第一个反射面号较大。"""

from __future__ import annotations

import copy
import math
import operator
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from .. import seidel, zmx
from ..material import Mirror
from ..system import OpticalSystem, paraxial_rays
from ..trace import trace
from .sampling import reaches, require_homogeneous_media, require_scalar_paraxial
from .spot import _grid


def ghost_surfaces(system):
    """有折射率跳变的透射面，以及可作为第一反射面的像面。"""
    return _ghost_surfaces(system, system.items)


def _ghost_surfaces(system, items):
    require_homogeneous_media(items, "ghost analysis")
    return tuple(it.index for k, it in enumerate(items) if not it.reflect and
                 (it.is_image or abs(it.n_after) != abs(system.n_before(k))))


@dataclass(frozen=True)
class GhostPath:
    """可直接交给 trace 的折返系统，original 给出逐次交点在原镜头中的面号。"""

    system: OpticalSystem
    original: tuple[int, ...]
    bounces: tuple[int, ...]


def _sides(s):
    before = s.before
    if s.type == "COORDBRK":
        before = zmx.TiltDecenter(*(s.params.get(i, 0.) for i in range(1, 6)), order=int(bool(s.params.get(6))))
    after = before.reverse() if before and s.reverse_after else s.after
    return before, after


def _reverse(pose):
    return None if pose is None else pose.reverse()


def _path_material(system, media, orig, step, first, physical_media):
    item = system.items[orig - 1]
    if step < 0:
        if item.reflect and orig != first:
            return Mirror()
        if not physical_media and orig > 1 and system.items[orig - 2].reflect:
            return None
        return media[orig - 1]
    if not physical_media and step == 1 and orig < first:
        # 真机将折返后的材料列再倒排；紧邻首反射的原镜面会在上一格再留下 MIRROR。
        if orig == first - 2 and system.items[orig].reflect:
            return Mirror()
        if not item.reflect and system.items[orig].reflect:
            return None
    return Mirror() if item.reflect else media[orig]


def ghost_path(system, first, second=None, *, physical_media=False):
    """在当前结构内展开单、双反射，冻结原面间距。单次反射返回到第 1 面。
    默认保留生成镜头的同顶点面和材料倒排约定；physical_media=True 按每段实际介质折返，用于能量分析。
    """
    first = operator.index(first)
    visited = system.items if second is not None else system.items[:max(0, first)]
    valid = _ghost_surfaces(system, visited)
    if first not in valid:
        raise ValueError("first bounce must be an index boundary or the image")
    if second is not None:
        second = operator.index(second)
        if second not in valid or second >= first:
            raise ValueError("second bounce must be an earlier index boundary")
    image = len(system.items)
    visits = [(i, 0) for i in range(1, first + 1)]
    visits.extend((i, -1) for i in range(first - int(physical_media), (second or 1) - 1, -1))
    turns = [first]
    if second is not None:
        turns.append(len(visits))
        visits.extend((i, 1) for i in range(second + int(physical_media), image + 1))

    lens = copy.deepcopy(system.lens)
    lens.mce, lens.mfe = [], []
    lens.num_configs = lens.current_config = 1
    lens.surfaces = [lens.surface(0)]
    media = [None]
    for it in system.items:
        media.append(media[-1] if it.reflect or it.type == "COORDBRK" else it.surface.material)
    stop = system.lens.stop_index
    if second is None and (stop is None or first < stop):
        stop = first
    used_stop = False
    for k, (orig, step) in enumerate(visits, 1):
        it = system.items[orig - 1]
        s = copy.deepcopy(it.surface)
        s.index, s.solves = k, {}
        before, after = _sides(s)
        previous = visits[k - 2][0] if k > 1 else 0
        following = visits[k][0] if k < len(visits) else None
        s.before = None if previous == orig else (_reverse(after) if previous > orig else before)
        s.after, s.thickness = None, 0.
        if following is not None:
            if following > orig:
                s.after, s.thickness = after, it.thickness
            elif following < orig:
                s.after, s.thickness = _reverse(before), -system.items[orig - 2].thickness
        if not physical_media and it.type != "COORDBRK" and s.aperture_code == 0 and it.semi > 0:
            s.aperture_code, s.ap_max = 1, it.semi
        if second is None and not physical_media and step == -1 and orig != first and before and not after and it.type != "COORDBRK":
            # MakeDoublePass 对普通面的返程面后只复制反向偏心；坐标断点另按完整逆变换处理。
            s.after = zmx.TiltDecenter(-before.decenter_x, -before.decenter_y)
        if it.type == "COORDBRK":
            s.type, s.params = "STANDARD", {}
        s.reverse_after = False
        s.material = Mirror() if k in turns else _path_material(system, media, orig, step, first, physical_media)
        s.is_stop = orig == stop and not used_stop
        used_stop |= s.is_stop
        lens.surfaces.append(s)
    return GhostPath(OpticalSystem(lens, system.wavelength, glasses=system.glasses,
                                   allow_unverified=system.allow_unverified, sag_normals=system.sag_normals), tuple(i for i, _ in visits), tuple(turns))


def spot_radius(block, surface=None):
    """指定面上通过孔径且成功到达的实光线，相对质心的 RMS 半径；无有效光线时返回 None。"""
    surface = block.surface_index[-1] if surface is None else surface
    k = block.surface_index.index(surface)
    keep = reaches(block, surface)
    if not np.any(keep):
        return None
    xy = np.column_stack((block.x[keep, k], block.y[keep, k]))
    return float(np.sqrt(np.mean(np.sum((xy - xy.mean(axis=0)) ** 2, axis=1))))


@dataclass(frozen=True)
class GhostFocus:
    """反射以后各面的近轴边缘/主光线高度、出射斜率、有符号焦移、有效 F 数及玻璃内实焦标志。"""

    first: int
    second: int | None
    surface: int
    marginal_height: float
    chief_height: float
    marginal_slope: float
    focus_distance: float
    f_number: float
    internal_focus: bool
    efl: float
    rms_radius: float | None


def ghost_focus(system, *, bounces=2, image_only=True, first_surface=1, last_surface=None, rings=6):
    """枚举指定原面号区间内所有反射组合，返回近轴量。单反射包含返程各面，双反射可只取像面。
    折返路径若需要有限高度实光线传递近轴量则报错。
    RMS 用轴上、当前波长的六角环形瞳采样，可指定环数；无有效交点时该列为 None。"""
    end = len(system.items) if last_surface is None else operator.index(last_surface)
    if not 1 <= first_surface <= end <= len(system.items) or bounces not in (1, 2):
        raise ValueError("invalid surface range or bounce count")
    if not 1 <= operator.index(rings) <= 128:
        raise ValueError("pupil rings must be between 1 and 128")
    px, py = _grid(rings, "hexapolar").T
    visited = system.items if bounces == 2 else system.items[:end]
    candidates = [i for i in _ghost_surfaces(system, visited) if first_surface <= i <= end]
    pairs = [(i, None) for i in candidates] if bounces == 1 else [(i, j) for j, i in combinations(candidates, 2)]
    rows = []
    for first, second in pairs:
        path = ghost_path(system, first, second)
        require_scalar_paraxial(path.system)
        marginal, chief = seidel.paraxial(path.system)
        items = path.system.items
        real = trace(path.system, px, py)
        unit = paraxial_rays(items, 1., 0.)
        for k, it in enumerate(items):
            if k + 1 < len(items) and path.original[k] == path.original[k + 1]:
                continue
            if k + 1 < path.bounces[0] or (second is not None and image_only and not it.is_image):
                continue
            h, _, u = marginal[k]
            distance = -h / u if u else math.inf
            f_number = 1 / (2 * abs(u * it.n_after)) if u else math.inf
            efl = -1 / (unit[k][2] * it.n_after) if unit[k][2] else math.inf
            inside = abs(it.n_after) != 1 and min(0., it.thickness) < distance < max(0., it.thickness)
            rows.append(GhostFocus(first, second, path.original[k], h, chief[k][0], u, distance, f_number, inside, efl,
                                   spot_radius(real, it.index)))
    return tuple(rows)
