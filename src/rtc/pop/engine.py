"""以首个指定面的入射垂轴面为起点，按面序传播 POP 场。"""

from dataclasses import replace
from pathlib import Path
import cmath
import math
import operator

from .. import zmx
from ..analysis.sampling import field_xy
from ..system import OpticalSystem
from ..material import CatalogGlass, TableGlass
from ..material.absorption import internal_transmission
from .beam import BeamPlane
from .propagators import propagate_axis
from .resample import surface_sampling
from .surfaces import surface_transfer
from .unpolarized import propagate_unpolarized


def _space(beam, distance, attenuation=1.):
    f = beam.field
    def transport(values):
        values, dx = propagate_axis(values, 1, f.dx, f.wavelength_mm, beam.pilot_x, distance)
        values, dy = propagate_axis(values, 0, f.dy, f.wavelength_mm, beam.pilot_y, distance)
        return values, dx, dy
    ex, dx, dy = transport(f.ex)
    ey = None if f.ey is None else transport(f.ey)[0]
    pilots = tuple(replace(p, position=p.position+distance) for p in (beam.pilot_x, beam.pilot_y))
    ny, nx = ex.shape
    field = replace(f, ex=ex*attenuation, ey=None if ey is None else ey*attenuation, dx=dx, dy=dy, x_min=-(nx//2)*dx, y_min=-(ny//2)*dy,
                    reference_radii=tuple(p.reference_radius for p in pilots))
    return BeamPlane(beam.surface, field, *pilots, beam.index)


def _surface(system, k, beam):
    return surface_sampling(surface_transfer(system, k, beam), system.items[k].surface)


def advance(system, k, beam):
    """将上一出射面传播到下一出射面，k 为 OpticalSystem.items 的索引。"""
    previous = system.items[k-1]
    attenuation = 1.
    if beam.field.ey is not None and isinstance(previous.medium, (CatalogGlass, TableGlass)):
        attenuation = math.sqrt(internal_transmission(previous.medium.glass, system.wavelength, previous.thickness))
    return _surface(system, k, _space(beam, previous.thickness, attenuation))


def propagate(system, settings, *, end=None):
    """从镜头或给定波长的 OpticalSystem 生成所选范围内每个面的出射复场。长度单位 mm。

    启用偏振并使用镜头的非偏振设置时，每面返回 IncoherentPlane，可分别访问两个正交态与非相干输出。
    已对账的主路径是轴上透射镜头。宽束与两轴束腰不等的导引束在曲面后可能留有整体相位误差。
    在接近零振幅的像元，微小场误差也会显著影响相位角。
    """
    from .launch import launch
    if isinstance(system, (str, Path)):
        lens = zmx.parse(system)
        if not 0 <= settings.wave <= len(lens.active_wavelengths):
            raise ValueError("POP wavelength number out of range")
        system = OpticalSystem(lens, lens.wavelengths[settings.wave-1][0] if settings.wave else None)
    elif settings.wave and (settings.wave > len(system.lens.active_wavelengths) or
                            system.wavelength != system.lens.wavelengths[settings.wave-1][0]):
        raise ValueError("POP wavelength does not match the optical system")
    end = settings.end if end is None else operator.index(end)
    end = len(system.items) if not end else end
    if not 1 <= settings.start <= end <= len(system.items):
        raise ValueError("invalid POP surface range")
    if (system.lens.units != "MM" or system.has_pose or any(field_xy(system, settings.field))
            or any(it.type not in {"STANDARD", "PARAXIAL"} or it.reflect for it in system.items[:end])):
        raise NotImplementedError("POP surface transfer requires centered, on-axis, transmissive standard or paraxial surfaces in mm")
    if settings.source != "File" and settings.polarization and settings.jones is None:
        pol = system.lens.polarization
        if pol.unpolarized:
            return propagate_unpolarized(system, settings, end=end)
        settings = replace(settings, jones=(cmath.rect(pol.jx, math.radians(pol.x_phase)),
                                            cmath.rect(pol.jy, math.radians(pol.y_phase))))
    start = settings.start - 1
    beam = launch(settings, system.wavelength*.001, system.n_before(start))
    rows = [_surface(system, start, beam)]
    for k in range(start+1, end):
        rows.append(advance(system, k, rows[-1]))
    return tuple(rows)
