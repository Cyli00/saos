import numpy as np


def reference_path(x, y, u, v, pilots, *, direction=None):
    px, py = pilots
    cx, cy = ((1/complex(p.position, p.rayleigh)).real for p in pilots)
    if direction is not None and cx == cy:
        l, m, n = direction
        dot = n + cx*(u*l+v*m)
        square = (u*u+v*v)*cx*cx
        discriminant = dot*dot-square
        if np.any(discriminant < 0):
            raise NotImplementedError("a POP probing ray misses the pilot reference sphere")
        sphere = cx*(u*u+v*v)/(dot+np.sqrt(discriminant))
    else:
        sphere = (u*u*cx + v*v*cy)/(1+np.sqrt(1+(u*cx)**2+(v*cy)**2))
    return sphere + .5*(x*x*(1/px.reference_radius-cx) + y*y*(1/py.reference_radius-cy))


def sample_area_ratio(u, v, dx, dy):
    return np.gradient(u, dx, axis=1)*np.gradient(v, dy, axis=0)


def surface_power_scale(ex, ey, illuminated, area_ratio, grid_scale):
    intensity = abs(ex)**2
    if ey is not None:
        intensity += abs(ey)**2
    power = np.where(illuminated, intensity, 0.)
    received = np.sum(power/area_ratio)*grid_scale[0]*grid_scale[1]
    if received <= 0.:
        return 1.
    scale = np.sqrt(power.sum()/received)
    return scale if abs(scale-1.) > 1e-5 else 1.
