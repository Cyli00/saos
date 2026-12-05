"""ABCD 的两轴矩阵先作用于高度和折射率加权斜率，然后经平面 Snell 折射。"""

import math

from numba import njit

from .surface_layout import COEFF


@njit(cache=True, nogil=True, error_model="numpy")
def apply(row, x, y, l, m, n, before, after, tangents, first, end, variables, columns, weights):
    ax, bx, cx, dx, ay, by, cy, dy = row[COEFF:COEFF+8]
    u, v = before*l/n, before*m/n
    qx, qy = (cx*x+dx*u)/after, (cy*y+dy*v)/after
    nz = math.copysign(1./math.sqrt(1.+qx*qx+qy*qy), n)
    for j in range(tangents.shape[0]):
        tx, ty = tangents[j, 0], tangents[j, 1]
        du = before*(tangents[j, 3]-l*tangents[j, 5]/n)/n
        dv = before*(tangents[j, 4]-m*tangents[j, 5]/n)/n
        dqx, dqy = cx*tx+dx*du, cy*ty+dy*dv
        tx, ty = ax*tx+bx*du, ay*ty+by*dv
        for link in range(first, end):
            if variables[link] != j:
                continue
            i = columns[link]-COEFF
            w = weights[link]
            if i == 0 or i == 1:
                tx += w*(x if i == 0 else u)
            elif i == 2 or i == 3:
                dqx += w*(x if i == 2 else u)
            elif i == 4 or i == 5:
                ty += w*(y if i == 4 else v)
            elif i == 6 or i == 7:
                dqy += w*(y if i == 6 else v)
        dqx, dqy = dqx/after, dqy/after
        dn = -(qx*dqx+qy*dqy)*nz**3
        tangents[j, 0], tangents[j, 1] = tx, ty
        tangents[j, 3], tangents[j, 4], tangents[j, 5] = nz*dqx+qx*dn, nz*dqy+qy*dn, dn
    return ax*x+bx*u, ay*y+by*v, qx*nz, qy*nz, nz
