"""梯度折射率、局部空间导数与按工作波长打包的原生介质系数。"""


from pathlib import PureWindowsPath

import numpy as np
from numba import njit

from .material.air import standard_pressure_scale
from .material.types import MaterialUnsupported
from .textio import decode_text

KINDS = {f"GRINSUR{i}" if i < 10 else f"GRINSU{i}": i for i in (*range(1, 11), 12)}
LAST_PAR = {1: 4, 2: 8, 3: 8, 4: 8, 5: 10, 6: 1, 7: 5, 8: 8, 9: 3, 10: 8, 12: 63}
CURVATURE, RADIAL, ZMAX, SPECTRAL, WAVE2, REF2, SELLMEIER = 64, 65, 77, 78, 79, 80, 81
AIR_SCALE = SELLMEIER + 48
WIDTH = AIR_SCALE + 1
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _poly(p, first, count, stride, x):
    value = derivative = 0. * (p[0]+x)
    for j in range(count-1, -1, -1):
        derivative = derivative*x + value
        value = value*x + p[first+j*stride]
    return value, derivative


@njit(**_JIT)
def _add_powers(n, p, first, count, stride, x):
    derivative = 0.*n
    lower = 1. + derivative
    power = x
    for j in range(count):
        coefficient = p[first+j*stride]
        n += coefficient*power
        derivative += (j+1)*coefficient*lower
        lower, power = power, power*x
    return n, derivative


@njit(**_JIT)
def analytic_gradient(p, x, y, z):
    """给定入口局部坐标，返回折射率和三个偏导；同一表达式传播复数切向。"""
    kind = int(p[0].real)
    zero = 0.*(x+y+z+p[0])
    nx = ny = nz = zero
    n = p[2]+zero
    r2 = x*x+y*y
    if kind == 1:
        n += p[3]*r2
        g = 2.*p[3]
        if p[4] != 0. and r2.real > 0.:
            r = np.sqrt(r2)
            n += p[4]*r
            g += p[4]/r
        nx, ny = x*g, y*g
    elif kind in (2, 3, 6, 9):
        if kind in (6, 9):
            n, g = _poly(p, RADIAL, 5, 1, r2)
        else:
            count = 6 if kind == 2 else 3
            g, dg = _poly(p, 3, count, 1, r2)
            n += r2*g
            g += r2*dg
        if kind == 2:
            n = np.sqrt(n)
            g /= 2.*n
        nx, ny = 2.*x*g, 2.*y*g
        if kind == 3:
            a, b = _poly(p, 6, 3, 1, z)
            n += z*a
            nz = a+z*b
    elif kind == 4:
        n += x*(p[3]+x*p[4])+y*(p[5]+y*p[6])+z*(p[7]+z*p[8])
        nx, ny, nz = p[3]+2*x*p[4], p[5]+2*y*p[6], p[7]+2*z*p[8]
    elif kind == 5:
        n, g = _add_powers(n, p, 3, 2, 1, r2)
        n, nz = _add_powers(n, p, 5, 4, 1, z)
        nx, ny = 2.*x*g, 2.*y*g
    elif kind == 7:
        radius = p[3]
        if radius.real == 0. and p[CURVATURE].real != 0.:
            radius = 1./p[CURVATURE]
        if radius.real == 0.:
            u = -z
            nz = -(p[4]+2.*p[5]*u)
        else:
            r = np.sqrt(r2+(radius-z)**2)
            if radius.real < 0.:
                r = -r
            u = (r2+z*(z-2.*radius))/(r+radius)
            d = (p[4]+2.*p[5]*u)/r
            nx, ny, nz = x*d, y*d, (z-radius)*d
        n += u*(p[4]+p[5]*u)
    elif kind == 8:
        tx, ty = p[6], p[7]
        tz = np.sqrt(1.-tx*tx-ty*ty)
        q = (tx*(x-p[4])+ty*(y-p[5])+tz*(z+p[2]))/p[ZMAX]
        slope = 1./p[ZMAX]
        if q.real < 0. or q.real > 1.:
            cap = int(p[8].real)
            if (q.real < 0. and cap < 2) or (q.real > 1. and cap not in (1, 3)):
                return np.nan+zero, zero, zero, zero
            q = zero + (1. if q.real > 1. else 0.)
            slope = zero
        n, a = _poly(p, RADIAL, 12, 1, q)
        nx, ny, nz = a*slope*tx, a*slope*ty, a*slope*tz
    elif kind == 10:
        u = -y if y.real < 0. else y
        n, d = _add_powers(n, p, 3, 6, 1, u)
        ny = -d if y.real < 0. else d
    elif kind == 12:
        order = int(p[2].real)
        n, nx = _add_powers(p[3]+zero, p, 4, order, 3, x)
        n, ny = _add_powers(n, p, 5, order, 3, y)
        n, nz = _add_powers(n, p, 6, order, 3, z)
    if p[SPECTRAL].real != 0.:
        n2, derivative = n*n, 2.*n
        for j in range(3):
            k = SELLMEIER+8*j
            a, da = _add_powers(p[k]+zero, p, k+1, 7, 1, n)
            b, db = _add_powers(p[k+24]+zero, p, k+25, 7, 1, n)
            den = p[WAVE2]-b
            factor = (p[WAVE2]-p[REF2])/den
            n2 += a*(p[WAVE2]-p[REF2])/den
            derivative += factor*(da+a*db/den)
        n = np.sqrt(n2)
        factor = derivative/(2.*n)
        nx, ny, nz = nx*factor, ny*factor, nz*factor
    return n, nx+zero, ny+zero, nz+zero


@njit(**_JIT)
def index_gradient(p, x, y, z):
    """Gradient 5、10、12 在原生步进中以 Δt/10000 的正向位移求空间梯度。"""
    n, nx, ny, nz = analytic_gradient(p, x, y, z)
    if int(p[0].real) in (5, 10, 12):
        h = p[1]*1e-4
        nx = (analytic_gradient(p, x+h, y, z)[0]-n)/h
        ny = (analytic_gradient(p, x, y+h, z)[0]-n)/h
        nz = (analytic_gradient(p, x, y, z+h)[0]-n)/h
    return n, nx, ny, nz


def _records(folder, filename, name, length):
    if PureWindowsPath(filename).name != filename:
        raise MaterialUnsupported(f"invalid GRIN catalog filename {filename!r}")
    path = folder / filename
    if not path.is_file() and folder.is_dir():
        path = next((f for f in folder.iterdir() if f.name.upper() == filename.upper()), path)
    if path.is_file() and path.stat().st_size > 4*1024*1024:
        raise MaterialUnsupported(f"oversized GRIN catalog {path}")
    try:
        lines = [line.split() for line in decode_text(path.read_bytes()).splitlines() if line.strip()]
    except OSError as exc:
        raise MaterialUnsupported(f"cannot read GRIN catalog {path}") from exc
    if lines and lines[0][0].upper() == "VERSION":
        if lines.pop(0)[1:] != ["1"]:
            raise MaterialUnsupported(f"unsupported {filename} version")
    for i in range(0, len(lines), length):
        if lines[i][0].upper() == name.upper():
            record = lines[i:i+length]
            if len(record) == length:
                return record
            break
    raise MaterialUnsupported(f"{filename}: missing or incomplete profile {name!r}")


@njit(**_JIT)
def interface_index(p, x, y, z):
    """真机实光线只在入口乘空气修正；近轴折射在两界面都使用它。"""
    return analytic_gradient(p, x, y, z)[0]*p[AIR_SCALE]


def profile(surface, wave, folder, profile_file="PROFILE.GRD", *, environment=None):
    kind = KINDS[surface.type]
    p = np.zeros(WIDTH)
    p[0] = kind
    p[AIR_SCALE] = 1.
    if environment is not None and environment.adjust:
        local = surface.local_environment or environment
        p[AIR_SCALE] = standard_pressure_scale(wave, local, environment)
    for j, value in surface.params.items():
        if 1 <= j <= LAST_PAR[kind]:
            p[j] = value
    if not np.isfinite(p).all() or p[1] <= 0.:
        raise ValueError(f"surface {surface.index}: GRIN requires finite coefficients and a positive step")
    if kind == 12 and (p[2] != int(p[2]) or not 0 <= p[2] <= 20):
        raise ValueError("Gradient 12 order must be an integer from 0 to 20")
    p[CURVATURE] = surface.curvature
    name = getattr(surface.material, "name", "")
    if kind == 8:
        rows = _records(folder, profile_file, name, 13)
        name = rows[0][1]
        p[ZMAX] = float(rows[0][2])
        p[RADIAL:RADIAL+12] = [float(a[0]) for a in rows[1:]]
        if p[ZMAX] <= 0. or p[6]**2+p[7]**2 >= 1. or p[8] not in (0.,1.,2.,3.):
            raise ValueError("invalid Gradium thickness, tilt or capping")
    if kind in (5, 8, 10, 12) and name:
        rows = _records(folder, "SGRIN.DAT", name, 10)
        lo, hi = map(float, rows[1])
        if not lo <= wave <= hi:
            raise MaterialUnsupported(f"{name}: wavelength outside {lo}–{hi} µm")
        p[SPECTRAL], p[WAVE2], p[REF2] = 1., wave*wave, float(rows[2][0])**2
        nk, nl = map(int, rows[3])
        for j, row in enumerate(rows[4:]):
            size = nk if j < 3 else nl
            if not 1 <= size <= 8 or len(row) != size:
                raise ValueError(f"{name}: invalid Sellmeier coefficients")
            start = SELLMEIER+8*j
            p[start:start+size] = [float(v) for v in row]
    if kind == 8:
        from .gradium import fit_profile

        p[RADIAL:RADIAL+12] = fit_profile(p[RADIAL:RADIAL+12], p[SELLMEIER:AIR_SCALE].reshape(6, 8), p[WAVE2], p[REF2])
        p[SPECTRAL] = 0.
    if kind == 6:
        rows = _records(folder, "GLC.DAT", name, 21)
        w2 = (1000.*wave)**2
        data = np.array([float(row[0]) for row in rows[1:]]).reshape(5, 4)
        p[RADIAL:RADIAL+5] = data @ [1., w2, 1./w2, 1./w2**2]
    if kind == 9:
        rows = _records(folder, "GRADIENT_9.DAT", name, 6)
        b, c, k0, k1, k2 = (float(row[0]) for row in rows[1:])
        n0 = b+c/wave**2
        p[RADIAL:RADIAL+2] = n0, -.5*n0*(k0+k1/wave**2+k2/wave**4)**2
    if not np.isfinite(p).all():
        raise ValueError(f"{name}: nonfinite GRIN catalog coefficients")
    return p
