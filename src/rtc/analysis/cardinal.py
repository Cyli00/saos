"""一阶系统量、成对基准面的基点位置以及逐面近轴光线。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial

import numpy as np

from .. import firstorder, seidel
from ..registry import register
from ..system import paraxial_rays
from ..trace import trace


@dataclass(frozen=True)
class CardinalPoints:
    """每对数依次为物方、像方量，位置相对首、末面顶点（mm）。"""

    focal_length: tuple
    focal_plane: tuple
    principal_plane: tuple
    anti_principal_plane: tuple
    nodal_plane: tuple
    anti_nodal_plane: tuple


def cardinal_points(system, first=1, last=None, axis="y"):
    """由两条独立近轴光线组成传递矩阵，求一组面的六对物像方基点数据。"""
    ids = [it.index for it in system.items]
    k = ids.index(first)
    end = len(ids) if last is None else ids.index(last)+1
    if end <= k or axis not in ("x", "y"):
        raise ValueError("invalid surface range or orientation")
    items = system.items[k:end]
    n = system.n_before(k)
    a, _, c = paraxial_rays(items, 1., 0., n, axis)[-1]
    b, _, d = paraxial_rays(items, 0., 1., n, axis)[-1]
    if c == 0:
        raise ValueError("afocal group has no finite cardinal planes")
    f0, f1 = (a*d-b*c)/c, -1/c
    z0, z1 = items[0].sign*d/c, -a/c
    return CardinalPoints((f0, f1), (z0, z1), (z0-f0, z1-f1), (z0+f0, z1+f1), (z0+f1, z1+f0), (z0-f1, z1-f0))


def _system_values(s):
    m, chief = seidel.paraxial(s)
    h, _, u = m[-1]
    hc, _, uc = chief[-1]
    z, r = s.pupil_reference()
    t = s.object_thickness if s.finite_object else 1e10
    if not u or s.stop is None:
        raise ValueError("finite image focus and a stop are required")
    pimh = hc - h*uc/u
    obj = chief[0][0] - t*chief[0][1]
    uy = u*(1-s.vignetting_factors(0., 0.).ravel()[3])
    return {"PIMH": pimh, "PMAG": pimh/obj if s.finite_object and obj else 0.,
            "AMAG": uc/chief[0][1] if chief[0][1] else np.nan,
            "OBSN": abs(s.n_before(0)*r)/np.hypot(r, z+t),
            "ISNA": abs(s.n_before(len(s.items)-1)*uy)/np.hypot(1., uy),
            "LINV": s.n_before(s.stop)*m[s.stop][0]*chief[s.stop][1]}


def first_order_data(system):
    """返回当前波长的一阶量；WFNO、ISFN、OBSN、ISNA 按主波长定义。"""
    data = _system_values(system)
    primary = system.primary_system()
    if primary is not system:
        ref = _system_values(primary)
        data.update({name: ref[name] for name in ("OBSN", "ISNA")})
    return {**data, "WFNO": firstorder.wfno(primary), "ISFN": firstorder.isfn(primary),
            "EFFL": firstorder.effl(system), "cardinal": cardinal_points(system)}


def paraxial_ray(system, surface, hx, hy, px, py):
    """指定面上的近轴交点、折射后方向、局部法向和斜率。瞳偏心不进入近轴光线。"""
    k = [it.index for it in system.items].index(surface)
    it = system.items[k]
    z, r = system.pupil_reference()
    _, _, cx, cy, angle = system.vignetting_factors(hx, hy).ravel()
    u, v = px*(1-cx), py*(1-cy)
    c, s = np.cos(np.radians(angle)), np.sin(np.radians(angle))
    target = r*np.array((u*c-v*s, u*s+v*c))
    if system.finite_object:
        origin = np.asarray(system.object_point(hx, hy))
        slopes = (target-origin)/(z+system.object_thickness)
        heights = origin+system.object_thickness*slopes
    else:
        slopes = np.asarray(system.field_slopes(hx, hy))
        heights = target-z*slopes
    if any(getattr(item.shape, "real_paraxial_operand", False) for item in system.items[:k+1]):
        x, y, ux, uy = system.paraxial_path(heights, slopes, k, real_surfaces=True)[-1]
    else:
        (x, _, ux), (y, _, uy) = (paraxial_rays(system.items[:k+1], h, du, system.n_before(0), ax)[-1]
                                    for h, du, ax in zip(heights, slopes, ("x", "y")))
    l, m, n = np.array([ux, uy, 1.])/np.sqrt(1+ux*ux+uy*uy)
    nx, ny = it.shape.vertex_curvature("x")*x, it.shape.vertex_curvature("y")*y
    return {"PARX": x, "PARY": y, "PARZ": 0., "PARR": np.hypot(x, y), "PARA": l, "PARB": m, "PARC": n,
            "PANA": nx, "PANB": ny, "PANC": -np.sqrt(1-nx*nx-ny*ny), "PATX": ux, "PATY": uy}


@register("CARD", summary="基点数据；Int1/2 首末面，Data1–3 波长、方向、数据编号", reconciled=True)
def _card(request):
    wave, direction, item = request.data[:3]
    if not wave.is_integer() or direction not in (0, 1) or not item.is_integer() or not 0 <= item <= 11:
        raise ValueError("invalid CARD wavelength, orientation or data selector")
    points = cardinal_points(request.system(int(wave)), request.int1, request.int2, "x" if direction else "y")
    pairs = (points.focal_length, points.focal_plane, points.principal_plane,
             points.anti_principal_plane, points.nodal_plane, points.anti_nodal_plane)
    return pairs[int(item)//2][int(item)%2]


def _system_operand(request, name):
    if request.int1 or (name in ("OBSN", "ISNA") and request.int2):
        raise ValueError("unused integer column")
    return _system_values(request.system(request.int2))[name]


def _ray_operand(request, name):
    return paraxial_ray(request.system(request.int2), request.int1, *request.data[:4])[name]


def _efl(request, axis):
    s = request.system()
    points = cardinal_points(s, request.int1, request.int2, axis)
    last = next(it for it in s.items if it.index == request.int2)
    return points.focal_length[1] / last.n_after


@register("EFLA", summary="指定面与下一面在空气中的等效焦距；Int1 首面，Int2 波长", reconciled=True)
def _efla(request):
    s = request.system(request.int2)
    k = [it.index for it in s.items].index(request.int1)
    if k + 1 >= len(s.items):
        raise ValueError("EFLA requires two successive surfaces")
    front, back = s.items[k:k+2]
    if front.surface.mirror:
        return 0.
    element = [replace(front, n_after=abs(front.n_after)), replace(back, n_after=-1. if back.surface.mirror else 1.)]
    slope = paraxial_rays(element, 1., 0.)[-1][2]
    return -back.sign / slope if slope else 1e8


@register("BSER", summary="轴上主光线像高与主波长焦距之比；Int2 光线波长", reconciled=True)
def _boresight(request):
    if request.int1:
        raise ValueError("BSER Int1 is unused")
    s = request.system(request.int2)
    b = trace(s, 0., 0.)
    if b.error[0]:
        raise ValueError("axial chief ray does not reach the image")
    return np.hypot(b.x[0, -1], b.y[0, -1]) / firstorder.effl(request.system())


@register("POWR", summary="单面近轴光焦度；Int1 面，Int2 波长", reconciled=True)
def _power(request):
    s = request.system(request.int2)
    k = [it.index for it in s.items].index(request.int1)
    it = s.items[k]
    if it.type != "STANDARD":
        raise NotImplementedError("POWR requires a standard surface")
    return (it.n_after - s.n_before(k))*it.shape.vertex_curvature("y")


@register("YNIP", summary="近轴边缘光线高度、面前折射率与入射角的积；Int1 面、Int2 波长", reconciled=True)
def _yni(request):
    s = request.system(request.int2)
    k = [it.index for it in s.items].index(request.int1)
    h, u, _ = seidel.paraxial(s)[0][k]
    return h*s.n_before(k)*(u + s.items[k].shape.vertex_curvature("y")*h)


for _name in ("PMAG", "AMAG", "PIMH", "LINV", "ISNA", "OBSN"):
    register(_name, summary="一阶光学量；ISNA/OBSN 用主波长，其余 Int2 波长", reconciled=True)(partial(_system_operand, name=_name))

for _name in ("PARX", "PARZ", "PARR", "PARA", "PARB", "PARC", "PANA", "PANB", "PANC", "PATX"):
    register(_name, summary="近轴光线；Int1 面，Int2 波长，Data1–4 为 Hx Hy Px Py", reconciled=True)(partial(_ray_operand, name=_name))

for _axis, _name in zip(("x", "y"), ("EFLX", "EFLY")):
    register(_name, summary="主波长的分段焦距；Int1/2 首末面", reconciled=True)(partial(_efl, axis=_axis))
