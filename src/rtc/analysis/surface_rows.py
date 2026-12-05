"""局部坐标下的面矢高、方向斜率与相位操作数。"""

from functools import partial

import numpy as np

from .. import geometry, grid_surface, kernel, surface_series, zoned
from ..sizing import auto_semi_diameters
from ..trace import trace
from ..zmx import TiltDecenter
from ..registry import register


def point_value(request, name):
    try:
        surface = request.lens.surface(request.int1)
    except KeyError as exc:
        raise ValueError(f"unknown surface {request.int1}") from exc
    shape = geometry.make(surface)
    x, y, arg, remove, bfs, orientation = request.data
    radius = surface.semi_diameter
    if name in ("SAGX", "SAGY"):
        return shape.sag(radius if name == "SAGX" else 0., radius if name == "SAGY" else 0.)[0]
    mode = request.int2
    if name == "BFSD":
        if surface.type == "STANDARD" and not surface.curvature:
            raise ValueError("a plane has no finite best-fit sphere radius")
        if surface.type != "STANDARD" or surface.conic or request.int2 not in (0,1,2):
            raise NotImplementedError("BFSD supports curvature, radius and vertex offset of an exact sphere")
        if x < 0 or x > y and y != 0:
            raise ValueError("invalid radial interval for a best-fit sphere")
        return (surface.curvature, 1./surface.curvature, 0.)[request.int2]
    if name == "OGSS":
        if surface.type != "STANDARD" or arg not in range(5) or np.hypot(x,y) > radius:
            raise NotImplementedError("OGSS outside the standard clear surface is unverified")
        return shape.sag(x,y)[0]
    if name == "TSAG":
        if any(request.data[2:]):
            if mode != 1:
                raise NotImplementedError("tilted TSAG with a mechanical edge is unverified")
            z, tx, ty, tz = request.data[2:]
            direction = geometry.transform(TiltDecenter(0.,0.,tx,ty,tz))[:3,:3][2]
            distance = kernel.intersect(shape.mode, shape.row(), x,y,z,*direction)[0]
            if not np.isfinite(distance):
                raise ValueError("TSAG reference line misses the surface")
            return distance
        if mode == 0 and np.hypot(x,y) > radius:
            raise NotImplementedError("TSAG flat mechanical edge is unverified")
        if mode not in (0,1,2):
            raise ValueError("invalid TSAG mode")
        return shape.sag(x,y)[0]
    if name != "SDRV" and mode not in (0,1,2):
        raise ValueError("invalid surface coordinate mode")
    if name != "SDRV" and mode == 2:
        if name in ("SPHS", "PSLP") and not surface.semi_fixed:
            def rays(wave,hx,hy,px,py):
                return trace(request.system(wave),px,py,hx,hy)
            radius = auto_semi_diameters(request.system(), request.lens, len(request.lens.active_wavelengths), rays)[surface.index]
        x, y = radius*x, radius*y
    if name in ("SPHS","SPHD","PSLP"):
        if name == "PSLP":
            if surface.type in ("STANDARD","EVENASPH"):
                return 0.
            if surface.type != "BINARY_2" or remove not in (0,1,2) or orientation != 0:
                raise NotImplementedError("PSLP supports unshifted radial Binary 2 phase slopes")
            row = shape.row()
            _,dx,dy = surface_series.gradient(row,x,y)
            r = np.hypot(x,y)
            return row[kernel.ORDER]*(dx*x+dy*y)/(2*np.pi*r) if r else 0.
        if name == "SPHD" and arg not in range(5):
            raise NotImplementedError("SPHD selector is unverified")
        if name == "SPHS" and (arg or remove):
            raise NotImplementedError("SPHS phase removal and coefficient outputs are unverified")
        row = shape.row()
        if surface.type == "BINARY_2":
            return row[kernel.ORDER]*surface_series.gradient(row,x,y)[0]/(2*np.pi)
        if surface.type in ("BINARY_3", "BINARY_4"):
            return zoned.phase(row, x, y)[0]
        if surface.type == "GRID_PHA":
            return row[kernel.ORDER]*grid_surface.evaluate(row, x, y, -1)[0]/(2*np.pi)
        if surface.type in ("STANDARD", "EVENASPH"):
            return 0.
        raise NotImplementedError(f"SPHS for {surface.type} is unverified")
    if name == "SDRV":
        if arg not in (0,1):
            raise NotImplementedError("SDRV second derivatives are unverified")
        orientation = arg
    elif arg or remove or bfs:
        raise NotImplementedError("SSLP off-axis coordinates and reference subtraction are unverified")
    if orientation not in (0,1,2,3):
        raise ValueError("invalid slope orientation")
    distance = np.hypot(x,y)
    aperture = surface.ap_max if surface.aperture_code == 1 else radius
    if surface.aperture_code not in (0,1,10) or surface.ap_dx or surface.ap_dy or surface.ap_min:
        raise NotImplementedError("slope with a displaced or noncircular aperture is unverified")
    if distance > aperture and surface.aperture_code == 1:
        raise NotImplementedError("slope outside the clear aperture is unverified")
    h = .001*((distance or aperture) if orientation < 2 else aperture)
    if h <= 0:
        raise ValueError("a positive clear aperture is required for the slope stencil")
    ux,uy = (x/distance,y/distance) if distance else (1.,0.)
    directions = ((ux,uy),(-uy,ux),(1.,0.),(0.,1.))
    dx,dy = directions[int(orientation)]
    plus,minus = shape.sag(np.array([x+h*dx,x-h*dx]),np.array([y+h*dy,y-h*dy]))[0]
    return (plus-minus)/(2*h)


for _name in ("SAGX","SAGY","TSAG","SSLP","SDRV","SPHS","SPHD","PSLP","BFSD","OGSS"):
    register(_name,summary="Pointwise surface sag, slope or phase in local surface coordinates.",
             reconciled=True)(partial(point_value, name=_name))
