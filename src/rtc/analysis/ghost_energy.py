from __future__ import annotations

import operator
from dataclasses import dataclass

import numpy as np

from .. import kernel
from ..coating import lens_catalog
from ..trace import RayBlock, launched, trace
from .ghost import GhostPath, ghost_path, spot_radius
from .ghost_coating import coated_power
from .sampling import require_uniform_pupil
from .spot import _grid


def uncoated_reflectance(n_in, n_out, cosine):
    if not (np.isfinite(n_in) and np.isfinite(n_out) and n_in > 0 and n_out > 0):
        raise ValueError("refractive indices must be finite and positive")
    c = np.asarray(cosine, dtype=float)
    if not np.all(np.isfinite(c) & (c >= 0) & (c <= 1)):
        raise ValueError("incidence cosine must be between 0 and 1")
    if n_in == n_out:
        return np.zeros_like(c)
    ct = np.sqrt(np.maximum(0., 1 - (n_in / n_out) ** 2 * (1 - c ** 2)))
    ds, dp = n_in * c + n_out * ct, n_out * c + n_in * ct
    rs = np.divide(n_in * c - n_out * ct, ds, out=np.ones_like(c), where=ds != 0)
    rp = np.divide(n_out * c - n_in * ct, dp, out=np.ones_like(c), where=dp != 0)
    return .5 * (rs ** 2 + rp ** 2)


@dataclass(frozen=True)
class GhostImage:

    path: GhostPath
    rays: RayBlock
    ray_power: np.ndarray
    ghost_power: float
    nominal_power: float
    ghost_rms: float | None
    nominal_rms: float | None
    irradiance_ratio: float | None


def _power(path, block, interfaces, reflectance):
    system = path.system
    power = ((block.error == 0) & (block.vig == 0)).astype(float)
    for k, it in enumerate(system.items):
        if it.reflect and it.index not in interfaces:
            continue
        n1, n2 = interfaces.get(it.index, (abs(it.n_after), abs(system.n_before(k))))
        keep = power > 0
        if not np.any(keep):
            break
        _, dx, dy = it.shape.sag(block.x[keep, k], block.y[keep, k])
        cosine = np.abs(block.n[keep, k] - dx * block.l[keep, k] - dy * block.m[keep, k]) / np.sqrt(1 + dx ** 2 + dy ** 2)
        r = np.asarray(reflectance(path.original[k], n1, n2, np.minimum(cosine, 1.)), dtype=float)
        if not np.all(np.isfinite(r) & (r >= 0.) & (r <= 1.)):
            raise ValueError("surface power reflectance must be finite and between 0 and 1")
        power[keep] *= r if it.reflect else 1 - r
    return power


def ghost_image(system, first, second, *, hx=0., hy=0., density=12, reflectance=None, catalog=None):
    require_uniform_pupil(system.lens)
    if catalog is not None and reflectance is not None:
        raise ValueError("choose either a coating catalog or a scalar reflectance callback")
    density = operator.index(density)
    if not 1 <= density <= 128 or not np.isfinite([hx, hy]).all():
        raise ValueError("require a finite field and pupil density 1–128")
    path = ghost_path(system, first, second, physical_media=True)
    if reflectance is None and catalog is None and any(it.surface.coating for it in system.items):
        catalog = lens_catalog(system.lens)
    for k, item in enumerate(system.items):
        if abs(system.n_before(k)) == abs(item.n_after):
            continue
        if item.shape.diffractive:
            row = item.shape.row()
            if row[kernel.ORDER] and row[kernel.NTERM]:
                raise NotImplementedError(f"surface {item.index} ({item.type}): Fresnel incidence after diffraction is unsupported")
        if item.focal or item.type == "PARAX_XY":
            raise NotImplementedError(f"surface {item.index} ({item.type}): Fresnel incidence after an ideal lens is unsupported")
    pupil = _grid(density, "midpoint")
    px, py = pupil.T
    vx, vy = system.vignetted_pupil(px, py, hx, hy)
    start = launched(system, vx, vy, hx, hy, None)
    nominal = trace(system, px, py, hx, hy, start=start)
    ghost = trace(path.system, px, py, hx, hy, start=start)
    direct = GhostPath(system, tuple(it.index for it in system.items), ())
    if catalog is not None:
        power = coated_power(system, path, ghost, start, catalog)
        nominal_power = float(coated_power(system, direct, nominal, start, catalog).mean())
    else:
        if reflectance is None:
            def reflectance(surface, n1, n2, cosine):
                return uncoated_reflectance(n1, n2, cosine)
        interfaces = {path.bounces[0]: (abs(system.n_before(first - 1)), abs(system.items[first - 1].n_after)),
                      path.bounces[1]: (abs(system.items[second - 1].n_after), abs(system.n_before(second - 1)))}
        power = _power(path, ghost, interfaces, reflectance)
        nominal_power = float(_power(direct, nominal, {}, reflectance).mean())
    ghost_power = float(power.mean())
    nominal_rms, ghost_rms = spot_radius(nominal), spot_radius(ghost)
    ratio = None
    if nominal_power and nominal_rms:
        if ghost_power == 0.:
            ratio = 0.
        elif ghost_rms:
            ratio = (ghost_power / nominal_power) * (nominal_rms / ghost_rms) ** 2
    return GhostImage(path, ghost, power, ghost_power, nominal_power, ghost_rms, nominal_rms, ratio)
