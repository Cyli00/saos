"""梯度介质的光动量积分及带符号光程。步进坐标均相对于介质入口。"""

import numpy as np
from numba import njit

from . import grin

_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _advance(p, x, y, z, px, py, pz, h, field):
    """Sharma 四阶步，光程使用 n² 在两端的值和导数作 Hermite 积分。"""
    ni, nx, ny, nz = field(p, x, y, z)
    ax, ay, az = ni*nx, ni*ny, ni*nz
    half = h/2.
    h2 = h*h
    nb, nx, ny, nz = field(
        p, x+half*px+h2/8.*ax, y+half*py+h2/8.*ay, z+half*pz+h2/8.*az)
    bx, by, bz = nb*nx, nb*ny, nb*nz
    nc, nx, ny, nz = field(
        p, x+h*px+h2/2.*bx, y+h*py+h2/2.*by, z+h*pz+h2/2.*bz)
    sixth = h/6.
    x += h*(px+sixth*(ax+2.*bx))
    y += h*(py+sixth*(ay+2.*by))
    z += h*(pz+sixth*(az+2.*bz))
    power0 = ax*px+ay*py+az*pz
    px += sixth*(ax+4.*bx+nc*nx)
    py += sixth*(ay+4.*by+nc*ny)
    pz += sixth*(az+4.*bz+nc*nz)
    ne, nx, ny, nz = field(p, x, y, z)
    power1 = ne*(nx*px+ny*py+nz*pz)
    opl = half*(ni*ni+ne*ne)+h*sixth*(power0-power1)
    return x, y, z, px, py, pz, opl


@njit(**_JIT)
def _to_plane(p, x, y, z, l, m, n, target, controlled, field):
    ni = field(p, x, y, z)[0]
    px, py, pz = ni*l, ni*m, ni*n
    opl = 0.*ni
    step = p[1]
    bad = np.nan+opl
    if not 0. < step.real < np.inf or abs((target-z).real) > 1000000*step.real:
        return bad, bad, bad, bad, bad, bad, bad
    for _ in range(1000000):
        rem = target-z
        if not np.isfinite(ni.real) or ni.real <= 0. or abs(pz.real) < 1.e-12 or not np.isfinite(rem.real):
            break
        if controlled:
            cap = step/ni
            h = rem/pz
            if abs(h.real) > cap.real:
                h = cap if h.real > 0. else -cap
        else:
            dist = rem if abs(rem.real) <= step.real else (step if rem.real > 0. else -step)
            h = dist/ni if pz.real > 0. else -dist/ni
        trial = _advance(p, x, y, z, px, py, pz, h, field)
        if controlled:
            a, b, c, u, v, w, first = _advance(p, x, y, z, px, py, pz, h/2., field)
            aa, bb, cc, uu, vv, ww, second = _advance(p, a, b, c, u, v, w, h/2., field)
            halves = aa, bb, cc, uu, vv, ww, first+second
            error = 0.
            for k in range(7):
                error = max(error, abs((halves[k]-trial[k]).real)/(1.+abs(halves[k].real)))
            if error > 1.e-12:
                step = abs(h.real)*ni.real*max(.125, .8*(1.e-12/error)**.2)
                if step.real < 1.e-15:
                    break
                continue
            x, y, z, px, py, pz, seg = halves
            if error < 3.e-14 and 2.*step.real < p[1].real:
                step *= 2.
            done = abs((target-z).real) <= 2.e-14*(1.+abs(target.real))
        else:
            x, y, z, px, py, pz, seg = trial
            # 原生走完这一小步便停止，保留其实际 z 供后续矢高迭代使用。
            done = abs(h.real) < 1.e-4*step.real
        opl += seg
        if done:
            norm = np.sqrt(px*px+py*py+pz*pz)
            return x, y, z, px/norm, py/norm, pz/norm, opl
        ni = field(p, x, y, z)[0]
    return bad, bad, bad, bad, bad, bad, bad


@njit(**_JIT)
def propagate(p, x, y, z, l, m, n, target_z, error_controlled=False, exit_c=0., exit_k=0.):
    """先到出口顶点平面，再沿梯度介质修正至出口矢高，返回局部位置、方向及带符号光程。"""
    target = target_z
    opl = 0.*(x+target+p[0]+exit_c+exit_k)
    for iteration in range(64):
        if error_controlled:
            x, y, z, l, m, n, seg = _to_plane(p, x, y, z, l, m, n, target, True, grin.analytic_gradient)
        else:
            x, y, z, l, m, n, seg = _to_plane(p, x, y, z, l, m, n, target, False, grin.index_gradient)
        opl += seg
        r2 = x*x+y*y
        # 复步求导时负判别式开方得纯虚数，实部仍有限：先按实部判断光线是否落在出口二次面上
        disc = 1.-(1.+exit_k)*exit_c*exit_c*r2
        if disc.real < 0.:
            break
        sag = exit_c*r2/(1.+np.sqrt(disc))
        updated = target_z+sag
        if not np.isfinite(updated.real) or not np.isfinite(opl.real):
            break
        if abs((updated-target).real) < 1.e-12:
            # 平面曲率的切向仍改变交点，须走一次虚部的矢高修正。
            if iteration or exit_c.real != 0. or exit_c.imag == 0.:
                return x, y, updated, l, m, n, opl
        target = updated
    bad = np.nan+opl
    return bad, bad, bad, bad, bad, bad, bad
