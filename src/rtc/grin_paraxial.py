import numpy as np

from .grin_integrator import propagate


def paraxial_profile(profile):
    p = profile.copy()
    kind = int(p[0].real)
    if kind == 4:
        p[[3, 5]] = 0.
    elif kind == 8:
        p[4:8] = 0.
    elif kind == 10:
        p[3] = 0.
    elif kind == 12:
        p[4:6] = 0.
    return p


def transfer(p, thickness, axis):
    probe = .002
    axial = np.sqrt(1. / (1. + probe * probe))
    rows = []
    for height in (probe, -probe):
        if axis == "x":
            x, y, l, m = height, 0., probe*axial, 0.
        else:
            x, y, l, m = 0., height, 0., probe*axial
        x, y, _, l, m, n, _ = propagate(p, x, y, 0., l, m, axial, thickness)
        rows.append(np.array((x, l/n) if axis == "x" else (y, m/n)))
    a, c = (rows[0]-rows[1])/(2.*probe)
    b, d = (rows[0]+rows[1])/(2.*probe)
    return a, b, c, d
