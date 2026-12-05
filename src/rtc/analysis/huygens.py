"""像面平面波叠加与有限光瞳单元的衍射包络。"""

from __future__ import annotations

import numpy as np

from ..firstorder import wfno
from ..operands import Operands
from ..registry import register
from ..psf import _incoming_path
from ..trace import trace


def _disk(radius):
    axis = np.arange(-radius, radius+1)/radius
    px, py = np.meshgrid(axis, axis)
    disk = np.hypot(px, py) <= 1.-.5/radius
    return px[disk], py[disk]


def planar_image(system, hx, hy, *, pupil, pixels, delta, cell_width=None, reference_center=None):
    """单色平面波 PSF，中心为主光线，delta 为 µm，峰值以无像差中心强度归一化。
    cell_width 是矩形光瞳单元在像方两轴的方向余弦全宽（乘像方折射率）；零表示点采样。
    默认由透光样点两轴方向余弦相对均值的最大半宽确定，以主波长出瞳的 Airy 宽度为上限。"""
    values, _ = _plane(system, hx, hy, pupil, pixels, delta, cell_width, reference_center)
    return values


def _plane(system, hx, hy, pupil, pixels, delta, cell_width, reference_center):
    if system.lens.afocal_unit:
        raise NotImplementedError("afocal Huygens image sampling")
    if system.has_pose and not system.posed_exit_probe:
        raise NotImplementedError("Huygens cell width for this tilted or decentred pupil is not reconciled")
    if not isinstance(pupil, int) or not 4 <= pupil <= 256 or pupil % 2 or not isinstance(pixels, int) or not 2 <= pixels <= 512:
        raise ValueError("invalid pupil or image sampling")
    widths = np.zeros(2) if cell_width is None else np.asarray(cell_width, float)
    if widths.shape != (2,) or not np.isfinite(widths).all() or (widths < 0).any() or not np.isfinite(delta) or delta <= 0:
        raise ValueError("positive finite image delta and two finite nonnegative cell widths required")
    if system.items[-1].surface.curvature != 0:
        raise NotImplementedError("planar image sampling requires a flat image surface")
    chief = trace(system, [0.], [0.], hx, hy)
    if chief.error[0]:
        raise ValueError("chief ray cannot reach image surface")
    center = np.array([chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]])
    reference = chief.opl[0, -1] + chief.phase[0, -1] + _incoming_path(system, chief, hx, hy)[0]
    if reference_center is not None:
        center = np.asarray(reference_center, float)
    radius = pupil//2 - 1
    px, py = _disk(radius)
    lam = system.wavelength*.001
    coordinate = (np.arange(pixels)-pixels//2)*delta*.001/lam
    field = np.zeros((pixels, pixels), complex)
    total = 0.
    lower, upper = np.full(2, np.inf), np.full(2, -np.inf)
    direction_sum = np.zeros(2)
    samples = 0
    for start in range(0, len(px), 1024):
        u, v = px[start:start+1024], py[start:start+1024]
        rays = trace(system, u, v, hx, hy)
        ok = (rays.vig == 0) & (rays.error == 0)
        position = np.column_stack((rays.x[ok, -1], rays.y[ok, -1], rays.z[ok, -1]))
        cosines = np.column_stack((rays.l[ok, -1], rays.m[ok, -1], rays.n[ok, -1]))
        direction = cosines * (system.items[-1].sign * abs(system.items[-1].n_after))
        if not len(direction):
            continue
        if cell_width is None:
            transverse = direction[:, :2]
            lower = np.minimum(lower, transverse.min(axis=0))
            upper = np.maximum(upper, transverse.max(axis=0))
            direction_sum += transverse.sum(axis=0)
            samples += len(transverse)
        path = rays.opl[ok, -1] + rays.phase[ok, -1] + _incoming_path(system, rays, hx, hy)[ok] - reference
        path += np.sum((center-position)*direction, axis=1)
        amplitudes = np.sqrt(system.pupil_weight(u[ok], v[ok]))
        weights = amplitudes*np.exp(-2j*np.pi*path/lam)
        x = np.exp(-2j*np.pi*np.outer(direction[:, 0], coordinate))
        y = np.exp(-2j*np.pi*np.outer(coordinate, direction[:, 1]))
        field += (y*weights) @ x
        total += amplitudes.sum()
    if total <= 0:
        raise ValueError("no transmitted pupil samples")
    if cell_width is None:
        reference = Operands(system.primary_system())
        cap = reference.expd()/(1.22*abs(reference.expp()))
        if not np.isfinite(cap) or cap <= 0:
            raise NotImplementedError("Huygens cell width is undefined for this exit pupil")
        mean = direction_sum/samples
        extent = 2*max(np.max(upper-mean), np.max(mean-lower))
        widths = np.full(2, min(cap, extent)/radius)
    envelope = np.outer(np.sinc(coordinate*widths[1]), np.sinc(coordinate*widths[0]))
    return abs(field*envelope/total)**2, total

def image(systems, hx, hy, *, pupil, pixels, delta, polychromatic=False, normalize=False, centroid=False):
    """各波长对公共像点非相干叠加，强度按谱权重/λ²归一化，返回网格与微米像元间距。"""
    systems = [(s, w) for s, w in systems if w > 0]
    if not systems:
        raise ValueError("no positive wavelength weights")
    primary = systems[0][0].primary_system()
    if pupil not in (32, 64, 128, 256) or pixels not in (32, 64, 128, 256, 512):
        raise ValueError("unsupported Huygens pupil or image sampling")
    if not np.isfinite(delta) or delta < 0:
        raise ValueError("image delta must be finite and nonnegative")
    if np.any(primary.lens.vignetting):
        raise NotImplementedError("Huygens cell sampling with field vignetting factors is not reconciled")
    if any(item.reflect for item in primary.items) and any(item.focal is not None for item in primary.items):
        raise NotImplementedError("Huygens propagation through an ideal surface in a reflected path is not reconciled")
    if primary.stop is None:
        raise NotImplementedError("Huygens sampling requires an aperture stop")
    if delta == 0.:
        delta = max(s.wavelength for s, _ in systems)*wfno(primary)/np.sqrt(pupil)
    distance = abs(primary.exit_pupil()[0])
    corner2 = 2.*(pixels//2*delta*.001)**2
    excess = corner2/(np.hypot(distance, np.sqrt(corner2))+distance)
    if primary.lens.raw.get("HYPR", "HYPR 0").split()[1] != "0" or excess > min(s.wavelength for s, _ in systems)*.001/4:
        raise NotImplementedError("the selected or required spherical Huygens phase reference is not reconciled")
    center = None
    if centroid:
        px, py = _disk(pupil//2-1)
        mass = 0.
        moment = np.zeros(3)
        for s, weight in systems:
            for k in range(0, len(px), 8192):
                x, y = px[k:k+8192], py[k:k+8192]
                rays = trace(s, x, y, hx, hy)
                ok = (rays.vig == 0) & (rays.error == 0)
                weights = weight*s.pupil_weight(x[ok], y[ok])
                points = np.column_stack((rays.x[ok, -1], rays.y[ok, -1], rays.z[ok, -1]))
                mass += weights.sum()
                moment += weights @ points
        if not mass:
            raise ValueError("no transmitted rays for the Huygens centroid")
        center = moment/mass
    elif polychromatic:
        chief = trace(primary, [0.], [0.], hx, hy)
        center = [chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]]
    total, weight_sum = np.zeros((pixels, pixels)), 0.
    for s, weight in systems:
        intensity, amplitude = _plane(s, hx, hy, pupil, pixels, delta, None, center)
        spectral = weight*(amplitude/s.wavelength)**2
        total += spectral*intensity
        weight_sum += spectral
    total /= weight_sum
    if normalize and total.max() > 0:
        total /= total.max()
    return total, delta

def field_image(source, wave, field, pupil, pixels, delta, normalize=False, centroid=False):
    """镜头当前配置下的单色或复色 PSF。field 是视场号或有量纲的场坐标。"""
    lens = source.lens_view()
    if not isinstance(wave, int) or not 0 <= wave <= len(lens.active_wavelengths):
        raise ValueError("invalid wavelength number")
    if isinstance(field, int):
        if not 1 <= field <= len(lens.fields):
            raise ValueError("invalid field number")
        fx, fy = lens.fields[field-1][:2]
    else:
        fx, fy = field
        if np.any(lens.vignetting) and not any((fx, fy) == f[:2] for f in lens.fields):
            raise NotImplementedError("custom field with vignetting factors is not reconciled")
    sx, sy = source.system(lens.primary_wave)._field_scale()
    if (fx and not sx) or (fy and not sy):
        raise NotImplementedError("field direction has no normalization extent")
    waves = [(source.system(wave), 1.)] if wave else [(source.system(i), w) for i, (_, w) in enumerate(lens.active_wavelengths, 1) if w > 0]
    return image(waves, fx/sx if sx else 0., fy/sy if sy else 0., pupil=pupil, pixels=pixels, delta=delta,
                 polychromatic=not wave, normalize=normalize, centroid=centroid)


@register("STRH", reconciled=True, summary="Huygens Strehl ratio; Samp, Wave, Field, unused, Pol?, All Conf?")
def strehl(request):
    field, _, polarization, all_configurations = request.data[:4]
    if request.int1 not in range(1, 5) or field not in range(1, len(request.lens.fields)+1):
        raise ValueError("invalid Huygens Strehl sampling or field")
    if polarization or all_configurations:
        raise NotImplementedError("STRH supports the current configuration without polarization")
    n = 16 << request.int1
    wavelength = request.system(request.int2).wavelength if request.int2 else max(u for u, w in request.lens.active_wavelengths if w > 0)
    pitch = wavelength*wfno(request.system())/(2*np.sqrt(n))
    intensity, _ = field_image(request.source, request.int2, int(field), n, n, pitch, centroid=True)
    return intensity.max()
