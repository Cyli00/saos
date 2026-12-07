from __future__ import annotations

import numpy as np

from .. import kernel
from ..firstorder import wfno
from ..operands import Operands
from ..registry import register
from ..psf import incoming_path
from ..trace import trace


def _disk(radius):
    axis = np.arange(-radius, radius+1)/radius
    px, py = np.meshgrid(axis, axis)
    disk = np.hypot(px, py) <= 1.-.5/radius
    return px[disk], py[disk]


def planar_image(system, hx, hy, *, pupil, pixels, delta, cell_width=None, reference_center=None):
    values, _ = _plane(system, hx, hy, pupil, pixels, delta, cell_width, reference_center)
    return values


def _plane(system, hx, hy, pupil, pixels, delta, cell_width, reference_center, pretraced=None):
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
    chief = trace(system, [0.], [0.], hx, hy, endpoints_only=True)
    if chief.error[0]:
        raise ValueError("chief ray cannot reach image surface")
    center = np.array([chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]])
    reference = chief.opl[0, -1] + chief.phase[0, -1] + incoming_path(system, chief, hx, hy)[0]
    if reference_center is not None:
        center = np.asarray(reference_center, float)
    radius = pupil//2 - 1
    if pretraced is not None:
        px, py, rays = pretraced
    else:
        px, py = _disk(radius)
        rays = trace(system, px, py, hx, hy, endpoints_only=True)
    lam = system.wavelength*.001
    dc = delta*.001/lam
    c0 = -(pixels//2)*dc
    coordinate = (np.arange(pixels)-pixels//2)*dc
    ok = (rays.vig == 0) & (rays.error == 0)
    if not ok.any():
        raise ValueError("no transmitted pupil samples")
    scale_dir = system.items[-1].sign * abs(system.items[-1].n_after)
    pos_x, pos_y, pos_z = rays.x[ok, -1], rays.y[ok, -1], rays.z[ok, -1]
    dir_x = np.ascontiguousarray(rays.l[ok, -1] * scale_dir, dtype=np.float64)
    dir_y = np.ascontiguousarray(rays.m[ok, -1] * scale_dir, dtype=np.float64)
    dir_z = rays.n[ok, -1] * scale_dir
    if cell_width is None:
        lower = np.array([dir_x.min(), dir_y.min()])
        upper = np.array([dir_x.max(), dir_y.max()])
        mean = np.array([dir_x.mean(), dir_y.mean()])
    path = (rays.opl[ok, -1] + rays.phase[ok, -1] + incoming_path(system, rays, hx, hy)[ok] - reference
            + (center[0] - pos_x) * dir_x + (center[1] - pos_y) * dir_y + (center[2] - pos_z) * dir_z)
    amplitudes = np.sqrt(system.pupil_weight(px[ok], py[ok]))
    total = float(amplitudes.sum())
    if total <= 0:
        raise ValueError("no transmitted pupil samples")
    phase_ang = (-2.0 * np.pi / lam) * path
    native = kernel._NATIVE
    if native is not None:
        w_re = np.ascontiguousarray(amplitudes * np.cos(phase_ang), dtype=np.float64)
        w_im = np.ascontiguousarray(amplitudes * np.sin(phase_ang), dtype=np.float64)
        if len(dir_x) * pixels <= 2000000:
            Y_mat, X_mat = native.huygens_phasors(dir_x, dir_y, w_re, w_im, int(pixels), float(c0), float(dc))
            field = Y_mat @ X_mat
        else:
            f_re, f_im = native.huygens_accumulate(dir_x, dir_y, w_re, w_im, int(pixels), float(c0), float(dc))
            field = f_re + 1j * f_im
    else:
        weights = amplitudes * np.exp(1j * phase_ang)
        field = np.zeros((pixels, pixels), complex)
        for start in range(0, len(dir_x), 1024):
            sl = slice(start, start + 1024)
            x = np.exp(-2j*np.pi*np.outer(dir_x[sl], coordinate))
            y = np.exp(-2j*np.pi*np.outer(coordinate, dir_y[sl]))
            field += (y*weights[sl]) @ x
    if cell_width is None:
        reference_op = Operands(system.primary_system())
        cap = reference_op.expd()/(1.22*abs(reference_op.expp()))
        if not np.isfinite(cap) or cap <= 0:
            raise NotImplementedError("Huygens cell width is undefined for this exit pupil")
        extent = 2*max(np.max(upper-mean), np.max(mean-lower))
        widths = np.full(2, min(cap, extent)/radius)
    envelope = np.outer(np.sinc(coordinate*widths[1]), np.sinc(coordinate*widths[0]))
    return abs(field*envelope/total)**2, total

def image(systems, hx, hy, *, pupil, pixels, delta, polychromatic=False, normalize=False, centroid=False):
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
    traced_cache = None
    if centroid:
        px, py = _disk(pupil//2-1)
        mass = 0.
        moment = np.zeros(3)
        traced_cache = []
        for s, weight in systems:
            rays = trace(s, px, py, hx, hy, endpoints_only=True)
            traced_cache.append((px, py, rays))
            ok = (rays.vig == 0) & (rays.error == 0)
            weights = weight*s.pupil_weight(px[ok], py[ok])
            points = np.column_stack((rays.x[ok, -1], rays.y[ok, -1], rays.z[ok, -1]))
            mass += weights.sum()
            moment += weights @ points
        if not mass:
            raise ValueError("no transmitted rays for the Huygens centroid")
        center = moment/mass
    elif polychromatic:
        chief = trace(primary, [0.], [0.], hx, hy, endpoints_only=True)
        center = [chief.x[0, -1], chief.y[0, -1], chief.z[0, -1]]
    total, weight_sum = np.zeros((pixels, pixels)), 0.
    for idx, (s, weight) in enumerate(systems):
        pre = traced_cache[idx] if traced_cache is not None else None
        intensity, amplitude = _plane(s, hx, hy, pupil, pixels, delta, None, center, pretraced=pre)
        spectral = weight*(amplitude/s.wavelength)**2
        total += spectral*intensity
        weight_sum += spectral
    total /= weight_sum
    if normalize and total.max() > 0:
        total /= total.max()
    return total, delta

def field_image(source, wave, field, pupil, pixels, delta, normalize=False, centroid=False):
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
