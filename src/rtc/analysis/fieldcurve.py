"""场曲与畸变。轴向焦移和像高单位为 mm，畸变以百分数表示。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import partial

import numpy as np

from ..registry import register
from ..trace import trace
from .sampling import field_xy, selection


@dataclass(frozen=True)
class FieldCurve:
    wave: int
    angle: np.ndarray
    sagittal: np.ndarray
    tangential: np.ndarray
    real_height: np.ndarray
    reference_height: np.ndarray
    distortion: np.ndarray
    focal_length: float | None


def _chief(system, hx, hy):
    rays = trace(system, 0., 0., hx, hy)
    xy = np.column_stack((rays.x[:, -1], rays.y[:, -1]))
    return np.where(rays.error[:, None] == 0, xy, np.nan)


def smia_rectangles(system, reference, half_width, aspect):
    """在方向斜率平面上取矩形的六条主光线，返回各矩形的 SMIA-TV 百分比。"""
    x, y = np.meshgrid([-1., 0., 1.], [-1., 1.], indexing="ij")
    grid = np.stack((x, y*aspect), axis=-1)
    width = np.atleast_1d(half_width)
    q = reference + width[:, None, None, None]*grid
    h = np.degrees(np.arctan(q)).reshape(-1, 2) / system._field_scale()
    points = _chief(system, *h.T).reshape(-1, 3, 2, 2)
    heights = np.linalg.norm(points[:, :, 1]-points[:, :, 0], axis=-1)
    left, center, right = heights.T
    return np.divide(100*((left+right)/2-center), center, out=np.zeros_like(center),
                     where=(center != 0) & np.isfinite(heights).all(axis=1))


def differential_focus(system, hx, hy):
    """返回每个场点沿 Px、Py 微移光线与主光线最接近平面的轴向焦移。"""
    if system.has_pose:
        raise NotImplementedError("field curvature on posed systems: differential chief-ray focus exceeds the 1e-9 mm tolerance")
    hx, hy = np.broadcast_arrays(np.atleast_1d(hx), np.atleast_1d(hy))
    rays = trace(system, [0., .001, 0.], [0., 0., .001], hx.ravel()[:, None], hy.ravel()[:, None])
    slopes = np.column_stack((rays.l[:, -1], rays.m[:, -1])) / rays.n[:, -1, None]
    intercept = np.column_stack((rays.x[:, -1], rays.y[:, -1])) - rays.z[:, -1, None] * slopes
    slopes, intercept = (v.reshape(-1, 3, 2) for v in (slopes, intercept))
    ds = slopes[:, 1:] - slopes[:, :1]
    dp = intercept[:, 1:] - intercept[:, :1]
    denom = (ds * ds).sum(axis=-1)
    valid = (rays.error.reshape(-1, 3) == 0)
    return np.divide(-(dp*ds).sum(axis=-1), denom, out=np.full_like(denom, np.nan),
                     where=(denom != 0) & valid[:, :1] & valid[:, 1:])


def coddington_focus(system, hx, hy):
    """旋转对称二次曲面在主光线上的解析弧矢、子午焦移。适用于无穷远角度物场和子午截面。"""
    if system.has_pose:
        raise NotImplementedError("Coddington focus on posed systems requires transporting the principal meridians between surfaces")
    if system.finite_object or any(it.type != "STANDARD" for it in system.items):
        raise NotImplementedError("Coddington focus requires an infinite conjugate and rotational conic surfaces")
    hx, hy = np.broadcast_arrays(np.atleast_1d(hx), np.atleast_1d(hy))
    if np.any(hx * hy != 0) or np.any(system.vignetting_factors(hx, hy)):
        raise NotImplementedError("Coddington focus requires a principal meridian without vignetting factors")
    b = trace(system, 0., 0., hx, hy)
    fx, fy = system.field_slopes(hx.ravel(), hy.ravel())
    n = 1/np.sqrt(1 + fx*fx + fy*fy)
    l, m = fx*n, fy*n
    vt, vs = np.zeros_like(n), np.zeros_like(n)
    prev_z = 0.
    for k, it in enumerate(system.items):
        x, y = b.x[:, k], b.y[:, k]
        z = it.vertex_z + b.z[:, k]
        if k:
            d = (z - prev_z)/n
            vt, vs = vt/(1 - d*vt), vs/(1 - d*vs)
        if it.is_image:
            break
        c, conic = it.surface.curvature, it.surface.conic
        r2 = x*x + y*y
        a = 1 - conic*c*c*r2
        cs = c/np.sqrt(a)
        ct = cs/a
        q = np.sqrt(1 - (1+conic)*c*c*r2)
        gx, gy = c*x/q, c*y/q
        nz = 1/np.sqrt(1 + gx*gx + gy*gy)
        ci = nz*(n-gx*l-gy*m)
        l, m, n = b.l[:, k], b.m[:, k], b.n[:, k]
        co = nz*(n-gx*l-gy*m)
        ni, no = system.n_before(k), it.n_after
        power = no*co - ni*ci
        vt = (power*ct + ni*ci*ci*vt)/(no*co*co)
        vs = (power*cs + ni*vs)/no
        prev_z = z
    with np.errstate(divide="ignore", invalid="ignore"):
        shifts = np.column_stack((n/vs, n/vt)) + b.z[:, -1, None]
    return np.where(b.error[:, None] == 0, shifts, np.nan)


def field_curvature_distortion(lens, *, wave=0, scan="+y", distortion="f_tan_theta", method="differential",
                               ignore_vignetting=True, aspect=1.):
    """按场角以 101 点扫描，返回每个波长的曲线。支持 F-tanθ、F-θ 及前缀 calibrated_ 的校准形式。

    smia_tv 以视场 1 为参考、aspect 为高宽比。differential 与分析窗口相同；coddington 计算无穷小光束的焦移。
    两种焦移方法都只支持共轴系统。
    """
    if scan not in ("+x", "-x", "+y", "-y") or method not in ("differential", "coddington"):
        raise ValueError("invalid scan or focus method")
    if distortion not in ("f_theta", "f_tan_theta", "calibrated_f_theta", "calibrated_f_tan_theta", "smia_tv"):
        raise ValueError("unknown distortion definition")
    if not np.isfinite(aspect) or aspect <= 0:
        raise ValueError("aspect ratio must be positive and finite")
    if lens.field_type != "ANGLE":
        raise NotImplementedError("field scan requires angular fields")
    clean = replace(lens, vignetting=[]) if ignore_vignetting else lens
    _, systems = selection(clean, 0, wave)
    axis = int(scan[1] == "y")
    sign = 1. if scan[0] == "+" else -1.
    result = []
    for w, system in systems.items():
        scale = system._field_scale()[axis]
        if not 0 < scale < 90:
            raise ValueError("require a nonzero field range below 90 degrees")
        h = sign * np.arange(101)/100
        hx, hy = (0*h, h) if axis else (h, 0*h)
        angle = scale*h
        q = np.abs(np.radians(angle))
        if distortion.endswith("tan_theta"):
            q = np.tan(q)
        if method == "coddington":
            sagittal, tangential = coddington_focus(system, hx, hy).T
        else:
            focus = differential_focus(system, hx, hy)
            sagittal, tangential = focus[:, 1-axis], focus[:, axis]
        coords = _chief(system, hx, hy)
        height = np.linalg.norm(coords - _chief(system, 0., 0.), axis=1)
        if distortion == "smia_tv":
            focal = None
            predicted = np.zeros_like(q)
            width_angle = q/aspect if scan == "+y" else q
            if np.any(width_angle >= np.pi/2) or 0 in system._field_scale():
                raise ValueError("SMIA requires finite angular field slopes on both axes")
            reference = np.asarray(field_xy(system, 1))*system._field_scale()
            percent = smia_rectangles(system, reference, np.tan(width_angle), aspect)
        elif distortion.startswith("calibrated"):
            focal = float(np.dot(q, height)/np.dot(q, q))
        else:
            probe = _chief(system, 0. if axis else sign*1e-5, sign*1e-5 if axis else 0.)
            focal = float(np.linalg.norm(probe - _chief(system, 0., 0.))/np.radians(scale*1e-5))
        if focal is not None:
            predicted = focal*q
            percent = np.divide(100*(height-predicted), predicted, out=np.zeros_like(h), where=predicted != 0)
        if distortion.startswith("calibrated"):
            percent[0] = percent[1]
        result.append(FieldCurve(w, angle, sagittal, tangential, height, predicted, percent, focal))
    return result


def _field_focus(request, axis):
    if request.int1:
        raise ValueError("Int1 is unused")
    focus = differential_focus(request.system(request.int2), *request.data[:2])[0, axis]
    if not np.isfinite(focus):
        raise ValueError("the differential rays have no finite focus")
    return focus


for _axis, _name in enumerate(("FCGS", "FCGT")):
    register(_name, summary="单边差分场曲（mm）；Int2 波长，Data1/2 归一化视场", reconciled=True)(partial(_field_focus, axis=_axis))
