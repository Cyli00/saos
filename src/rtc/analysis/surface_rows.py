"""局部坐标下的面矢高、方向斜率与相位操作数。"""

from functools import partial

import numpy as np

from .. import geometry, grid_surface, kernel, zoned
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
    if name == "TSAG":
        if any(request.data[2:]):
            raise NotImplementedError("TSAG reference displacement and tilt require a measured intercept")
        if mode == 0 and np.hypot(x,y) > radius:
            raise NotImplementedError("TSAG flat mechanical edge is unverified")
        if mode not in (0,1,2):
            raise ValueError("invalid TSAG mode")
        return shape.sag(x,y)[0]
    if name != "SDRV" and mode not in (0,1,2):
        raise ValueError("invalid surface coordinate mode")
    if name != "SDRV" and mode == 2:
        x, y = radius*x, radius*y
    if name == "SPHS":
        if arg or remove:
            raise NotImplementedError("SPHS phase removal and coefficient outputs are unverified")
        row = shape.row()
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


for _name in ("SAGX","SAGY","TSAG","SSLP","SDRV","SPHS"):
    register(_name,summary="Pointwise surface sag, slope or phase in local surface coordinates.",
             reconciled=True)(partial(point_value, name=_name))
