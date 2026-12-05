"""公差分析在指定空间频率使用的稀疏光瞳积分。"""

import numpy as np

from ..analysis.energy import geometric_cutoff
from ..analysis.sampling import field_xy
from ..trace import trace


def geometric_axes(source, field, frequency, sampling):
    lens = source.lens_view()
    if lens.afocal_unit or lens.apodization != "Uniform":
        raise NotImplementedError("sparse geometric MTF requires focal space and a uniform pupil")
    nodes, mass = np.polynomial.legendre.leggauss(sampling+2)
    arms = 4*(sampling+1)
    phi = 2*np.pi*(np.arange(arms)+.5)/arms
    rho = np.sqrt((1+nodes)/2)[:, None]
    x, y = (rho*np.cos(phi)).ravel(), (rho*np.sin(phi)).ravel()
    weights = np.repeat(mass, arms)
    hx, hy = field_xy(source.system(lens.primary_wave), field)
    otf = np.zeros(2, dtype=complex)
    flux = 0.
    for w, (_, weight) in enumerate(lens.active_wavelengths, 1):
        if not weight:
            continue
        s = source.system(w)
        b = trace(s, x, y, hx, hy)
        if np.any(b.error):
            raise ValueError("lost ray in sparse geometric MTF")
        u = np.minimum(1., frequency/geometric_cutoff(s, hx, hy))
        scale = 2/np.pi*(np.arccos(u)-u*np.sqrt(1-u*u))
        transfer = np.exp(2j*np.pi*frequency*np.column_stack((b.x[:, -1], b.y[:, -1])))
        otf += weight*scale*(weights @ transfer)
        flux += weight*weights.sum()
    return abs(otf)/flux
