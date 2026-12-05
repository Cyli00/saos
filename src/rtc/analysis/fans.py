"""横向像差、OPD、入瞳像差的子午与弧矢光线扇图。"""

from __future__ import annotations

import copy
import operator
from dataclasses import dataclass, replace

import numpy as np

from .. import psf, seidel, zmx
from ..system import OpticalSystem
from ..registry import register
from ..trace import trace
from .sampling import reaches, require_focal, selection


@dataclass(frozen=True)
class Fan:
    """一个视场、一个波长的一条曲线；被挡或追迹失败的采样为 NaN。"""

    field: int
    wave: int
    direction: str
    pupil: np.ndarray
    values: np.ndarray


def intermediate_image(system, surface, *, refocus=True):
    """按给定结构截取中间像面，可另加平面并放在该面的近轴焦点。"""
    ids = [it.index for it in system.items]
    k = ids.index(surface)
    it = system.items[k]
    if it.is_image:
        return system.lens
    image = copy.deepcopy(system.lens)
    image.current_config, image.num_configs, image.mce = 1, 1, []
    image.surfaces = [s for s in image.surfaces if s.index <= surface]
    for s, item in zip(image.surfaces[1:], system.items):
        s.thickness = item.thickness
    if refocus:
        h, _, u = seidel.paraxial(system)[0][k]
        if u == 0:
            if system.has_pose:
                raise NotImplementedError(
                    "posed intermediate fan has no finite paraxial focus; the afocal reference plane is unreconciled"
                )
            raise ValueError("intermediate group has no finite paraxial focus")
        image.surfaces[-1].thickness = -h/u
        medium = next((item.surface.material for item in reversed(system.items[:k+1]) if not item.reflect), None)
        plane = zmx.Surface(index=surface+1)
        plane.material = medium
        image.surfaces.append(plane)
    if system.stop is not None and k < system.stop:
        if system.lens.ray_aiming or system.lens.aperture_type == "OBNA":
            raise NotImplementedError("pre-stop intermediate focus with aiming or object-space NA")
        z, radius = system.pupil_reference()
        image.surfaces.insert(1, zmx.Surface(index=1, thickness=-z, is_stop=True, semi_diameter=radius))
        for j, s in enumerate(image.surfaces):
            s.index = j
        image.surfaces[0].thickness += z
        image.aperture_type, image.aperture_value = "EPD", 2*radius
    return image


def ray_fans(lens, kind="transverse", *, field=0, wave=0, rays=20, tangential="y", sagittal="x",
             check_apertures=True, vignetted_pupil=True, surface=None):
    """像面扇图；kind 为 transverse（有焦 µm、无焦用系统角度单位）、opd（波）或 pupil（%）。编号从 1 起，0 选全部视场或波长。

    rays 为每半轴采样数。横向扇图可分别选 x、y 分量；渐晕光瞳选项控制横坐标。多色横向扇图
    以主波长主光线为参考，单色以本波长为参考。OPD 的出瞳位置始终取主波长。
    有面位姿且截至所选面的光组无有限近轴焦点时，中间面的横向和 OPD 扇图不支持。
    """
    if kind not in ("transverse", "opd", "pupil"):
        raise ValueError("kind must be transverse, opd or pupil")
    if tangential not in ("x", "y") or sagittal not in ("x", "y"):
        raise ValueError("fan components must be x or y")
    rays = operator.index(rays)
    if rays < 1:
        raise ValueError("rays must be positive")
    if surface is not None:
        require_focal(lens)
        if kind == "pupil":
            raise ValueError("pupil fan is always evaluated at the stop")
        lens = intermediate_image(OpticalSystem(lens), surface)
    fields, systems = selection(lens, field, wave)
    rays = max(rays, 5)
    u = np.arange(-rays, rays + 1, dtype=float) / rays
    zeros = np.zeros_like(u)
    fans = []
    for number, hx, hy in fields:
        for w, system in systems.items():
            primary = system.primary_system()
            ref = system if wave else primary
            chief = trace(ref, [0], [0], hx, hy)
            image = system.items[-1].index
            dx, dy, cx, cy, _ = system.vignetting_factors(hx, hy).ravel()
            for direction, px, py, axis, component, q in (
                ("tangential", zeros, u, "y", tangential, dy + u * (1 - cy)),
                ("sagittal", u, zeros, "x", sagittal, dx + u * (1 - cx)),
            ):
                block = trace(system, px, py, hx, hy)
                surface = image
                if kind == "pupil":
                    if system.stop is None:
                        raise ValueError("pupil aberration requires a stop")
                    surface = system.items[system.stop].index
                    hit = getattr(block, axis)[:, system.stop]
                    values = 100 * (q - hit / primary.stop_pupil_radius())
                elif kind == "opd":
                    # 扇图的几何参考可穿过遮挡；孔径只遮掉曲线上的采样。
                    free = replace(block, vig=np.zeros_like(block.vig))
                    ref_chief = replace(chief, vig=np.zeros_like(chief.vig))
                    center, _, _ = psf.reference_sphere(ref, ref_chief)
                    distance = primary.exit_pupil()[0] / (ref.items[-1].sign * chief.n[0, -1])
                    reference = center, abs(distance), np.sign(distance)
                    normal = ref.items[-1].sign * np.array([chief.l[0, -1], chief.m[0, -1], chief.n[0, -1]]) if lens.afocal_unit else None
                    opd, _ = psf.opd_from_trace(system, free, chief_index=rays, reference=reference,
                                                experimental=True, hx=hx, hy=hy, plane_normal=normal)
                    values = opd * 1000 / system.wavelength
                elif lens.afocal_unit:
                    axis_index = 0 if component == "x" else 1
                    values = (block.image_angles()[:, axis_index] - chief.image_angles()[0, axis_index]) / zmx.RADIANS_PER_UNIT[lens.afocal_unit]
                else:
                    if chief.error[0]:
                        raise ValueError("chief ray does not reach the image")
                    values = (getattr(block, component)[:, -1] - getattr(chief, component)[0, -1]) * 1000
                valid = reaches(block, surface, check_apertures)
                # OpticStudio 的序列和文本都省略被截断区间之后的第一个有效点。
                valid[1:] &= valid[:-1].copy()
                fans.append(Fan(number, w, direction, q if vignetted_pupil else u, np.where(valid, values, np.nan)))
    return fans


def _single_ray(request, *, angular, component, at_surface=False, centroid=False):
    system = request.system(request.int2)
    hx, hy, px, py = request.data[:4]
    if not np.isfinite([hx, hy, px, py]).all():
        raise ValueError("field and pupil coordinates must be finite")
    if not at_surface and request.int1:
        raise ValueError("Int1 is unused")
    surface = request.int1 if at_surface else system.items[-1].index
    if at_surface and surface == 0:
        if system.finite_object:
            return 0.
        if system.lens.ray_aiming:
            raise NotImplementedError("TRAI at the object with ray aiming")
        x, y = system.vignetted_pupil([0., px], [0., py], hx, hy)
        return float(system.primary_system().pupil_radius() * np.hypot(x[1] - x[0], y[1] - y[0]))
    if surface not in [it.index for it in system.items]:
        raise ValueError(f"invalid sequential surface {surface}")
    ray = trace(system, [px], [py], hx, hy)
    if not reaches(ray, surface, False)[0]:
        raise ValueError(f"ray does not reach surface {surface}")
    data = ray.at(surface)
    keys = ("l", "m") if angular else ("x", "y")
    x, y = (float(data[k][0]) for k in keys)
    if not centroid:
        chief = trace(request.system(), [0], [0], hx, hy)
        if not reaches(chief, surface, False)[0]:
            raise ValueError(f"chief ray does not reach surface {surface}")
        ref = chief.at(surface)
        x, y = x - float(ref[keys[0]][0]), y - float(ref[keys[1]][0])
    return x if component == "x" else y if component == "y" else float(np.hypot(x, y))


@register("TRAI", summary="指定面上相对主波长主光线的横向像差半径", reconciled=True)
def transverse_radius(request):
    return _single_ray(request, angular=False, component="radius", at_surface=True)


@register("ANAR", summary="相对主波长主光线的方向余弦差的模", reconciled=True)
def angular_radius(request):
    return _single_ray(request, angular=True, component="radius")


@register("ANAX", summary="相对主波长主光线的 x 方向余弦差", reconciled=True)
def angular_x(request):
    return _single_ray(request, angular=True, component="x")


@register("ANAY", summary="相对主波长主光线的 y 方向余弦差", reconciled=True)
def angular_y(request):
    return _single_ray(request, angular=True, component="y")


@register("TRAD", summary="横向像差 x 分量；评价函数中另保留 y 给 TRAE", reconciled=True)
def transverse_x(request):
    return _single_ray(request, angular=False, component="x")


@register("TRAE", summary="上一个 TRAD 的 y 分量；单独求值为零", reconciled=True)
def transverse_saved_y(request):
    if request.int1:
        raise ValueError("Int1 is unused")
    request.wave(request.int2)
    return 0.


@register("ANAC", summary="相对方向余弦质心的模；单独求值的参考为零", reconciled=True)
def angular_centroid_radius(request):
    return _single_ray(request, angular=True, component="radius", centroid=True)


@register("ANCX", summary="相对方向余弦质心的 x 分量；单独求值的参考为零", reconciled=True)
def angular_centroid_x(request):
    return _single_ray(request, angular=True, component="x", centroid=True)


@register("ANCY", summary="相对方向余弦质心的 y 分量；单独求值的参考为零", reconciled=True)
def angular_centroid_y(request):
    return _single_ray(request, angular=True, component="y", centroid=True)
