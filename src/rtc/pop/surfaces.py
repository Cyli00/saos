"""在表面顶点切平面间追迹导引光线，按光程差、局部面积和表面孔径传递采样场。"""

import math
from dataclasses import replace

import numpy as np

from .. import kernel
from ..analysis.pop_fiber import PopField
from ..coating import CoatingFile, lens_catalog
from ..polarization import _transfer
from .beam import BeamPlane, Pilot


def _rays(local, x, y, cx, cy):
    x, y = np.broadcast_arrays(x, y)
    directions = np.column_stack(((x*cx).ravel(), (y*cy).ravel(), np.ones(x.size)))
    directions /= np.linalg.norm(directions, axis=1)[:, None]
    rays, error, vignetted, _ = kernel.trace(local, x.ravel(), y.ravel(), np.zeros(x.size), directions)
    if np.any(error):
        raise NotImplementedError("POP probing rays miss the surface or undergo total internal reflection")
    return rays[:, 0].reshape(*x.shape, 7), directions.reshape(*x.shape, 3), vignetted.reshape(x.shape)


def _pilot_after(local, pilots, scales, wavelength):
    widths = np.array([p.size for p in pilots])
    curve = np.array([(1 / complex(p.position, p.rayleigh)).real for p in pilots])
    offset = .001 * widths
    rays, _, _ = _rays(local, [offset[0], 0.], [0., offset[1]], *np.where(curve == 0., 1e-10, curve))
    powers = np.array([rays[0, 3]/rays[0, 0], rays[1, 4]/rays[1, 1]])
    powers[(curve == 0) & (abs(powers - 1e-10) < 1e-20)] = 0.
    q = 1/(powers - 1j * wavelength/(np.pi*(widths * scales)**2))
    return tuple(Pilot(v.real, v.imag, math.sqrt(wavelength*v.imag/np.pi)) for v in q)


def _phase_path(x, y, u, v, pilots):
    cx, cy = [(1/complex(p.position, p.rayleigh)).real for p in pilots]
    px, py = pilots
    sphere = (u*u*cx + v*v*cy)/(1 + np.sqrt(1 + (u*cx)**2 + (v*cy)**2))
    return sphere + .5*(x*x*(1/px.reference_radius-cx) + y*y*(1/py.reference_radius-cy))


def _jones(system, k, rays, incoming, field):
    item = system.items[k]
    if item.surface.coating_pickups:
        raise NotImplementedError("POP coating layer pickups")
    x, y, _, l, m, n, _ = rays.reshape(-1, 7).T
    incoming = incoming.reshape(-1, 3)
    _, zx, zy = item.shape.sag(x, y)
    normal = np.column_stack((-zx, -zy, np.ones_like(x)))
    normal /= np.linalg.norm(normal, axis=1)[:, None]
    cosine = abs(np.sum(normal*incoming, axis=1))
    angle = np.rad2deg(np.arccos(np.clip(cosine, 0., 1.)))
    catalog = lens_catalog(system.lens) if item.surface.coating else CoatingFile()
    coeff = catalog.coefficients(item.surface.coating, system.wavelength,
                                 system.lens.wavelengths[system.lens.primary_wave-1][0],
                                 system.n_before(k), item.n_after, angle, x=x, y=y,
                                 curvature=item.surface.curvature, modifiers=item.surface.coating_layers,
                                 reverse=item.n_after == 1. and system.n_before(k) != 1.)
    xy = np.column_stack((field.ex.ravel(), field.ey.ravel()))
    ez = -np.sum(xy*incoming[:, :2], axis=1)/incoming[:, 2]
    electric = np.column_stack((xy, ez))
    def length(a):
        return np.linalg.norm(a, axis=1)
    norm = length(electric)
    electric *= (length(xy)/np.where(norm == 0., 1., norm))[:, None]
    result = _transfer(electric, incoming, np.column_stack((l, m, n)), normal, coeff.ts, coeff.tp, False)
    norm = length(result[:, :2])
    result = result[:, :2] * (length(result)/np.where(norm == 0., 1., norm))[:, None]
    return tuple(component.reshape(field.ex.shape) for component in result.T)


def surface_transfer(system, k, beam):
    """把面前复场变换到同一顶点的面后参考系。"""
    it = system.items[k]
    field = beam.field
    n1, n2 = system.n_before(k), it.n_after
    if it.type == "STANDARD" and not (it.surface.curvature or it.surface.aperture_code or
                                       it.surface.coating or n1 != n2):
        return replace(beam, surface=it.index)
    local = system.packed().local_surface(k)
    ny, nx = field.ex.shape
    x, y = np.meshgrid((np.arange(nx)-nx//2)*field.dx, (np.arange(ny)-ny//2)*field.dy)
    before = beam.pilot_x, beam.pilot_y
    cx, cy = [(1/complex(p.position, p.rayleigh)).real for p in before]
    rays, incoming, vignetted = _rays(local, x, y, cx, cy)
    xh, yh, sag, l, m, n, _ = rays.transpose(2, 0, 1)
    u, v = xh-sag*l/n, yh-sag*m/n
    ix, iy = nx//2 + 1 + nx//32, ny//2 + 1 + ny//32
    scales = np.array([u[ny//2, ix]/x[ny//2, ix], v[iy, nx//2]/y[iy, nx//2]])
    wavelength = system.wavelength*.001/n2
    after = _pilot_after(local, before, scales, wavelength)
    gouy = sum(math.atan2(b.position, b.rayleigh) - math.atan2(a.position, a.rayleigh)
               for a, b in zip(before, after))/2
    optical_path = sag*(n1/incoming[..., 2]-n2/n)
    if it.type == "PARAXIAL":
        from .ideal import ideal_path
        optical_path += ideal_path(it, n1, n2, x, y, rays, before)
    aberration = (n2*_phase_path(x, y, u, v, after)-n1*_phase_path(x, y, x, y, before))-optical_path
    jac = (np.gradient(u, field.dx, axis=1)*np.gradient(v, field.dy, axis=0)
           - np.gradient(v, field.dx, axis=1)*np.gradient(u, field.dy, axis=0))
    if np.any(jac <= 0):
        raise NotImplementedError("POP probe grid folds within the surface transfer")
    factor = np.where(vignetted == 0, np.exp(1j*(gouy + 2*np.pi*aberration/(system.wavelength*.001)))/np.sqrt(jac), 0.)
    ex, ey = (field.ex, None) if field.ey is None else _jones(system, k, rays, incoming, field)
    dx, dy = field.dx*scales[0], field.dy*scales[1]
    out = PopField(ex*factor, dx, dy, -(nx//2)*dx, -(ny//2)*dy, wavelength,
                   field.input_power, None if ey is None else ey*factor, tuple(p.reference_radius for p in after))
    return BeamPlane(it.index, out, *after, n2)
