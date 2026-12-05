"""等距自然三次样条与周期面在镜头坐标系中的矢高、梯度和 Hessian。"""

import math

from numba import njit

from .surface_layout import COEFF, COUNT, RADIUS

SPLINE, PERIODIC, COSINE = -6, -7, -8
_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def spline(row, x, y, term):
    n = int(row[COUNT])
    h = row[RADIUS]
    r = math.hypot(x, y)
    u = r/h
    # 失败光线的坐标是 NaN，int(NaN) 在 Numba 里没有定义，会按越界下标读内存
    if not math.isfinite(u):
        return math.nan, math.nan, math.nan, math.nan, math.nan, math.nan
    i = min(int(u), n-1)
    b = u-i
    a = 1.-b
    if term < 0:
        y0, y1 = row[COEFF+i], row[COEFF+i+1]
        m0, m1 = row[COEFF+n+1+i], row[COEFF+n+2+i]
    else:
        y0, y1 = 1.*(term == i), 1.*(term == i+1)
        m0, m1 = 1.*(term == n+1+i), 1.*(term == n+2+i)
    f = a*y0+b*y1+((a**3-a)*m0+(b**3-b)*m1)/6.
    g = ((y1-y0)+((1.-3.*a*a)*m0+(3.*b*b-1.)*m1)/6.)/h
    k = (a*m0+b*m1)/(h*h)
    if r == 0.:
        return f, 0., 0., k, 0., k
    vx, vy = x/r, y/r
    a = g/r
    return f, g*vx, g*vy, a+(k-a)*vx*vx, (k-a)*vx*vy, a+(k-a)*vy*vy


@njit(**_JIT)
def periodic(row, x, y):
    a, kx, ky = row[COEFF]/4., row[COEFF+1]*2.*math.pi, row[COEFF+2]*2.*math.pi
    cx, cy = math.cos(kx*x), math.cos(ky*y)
    sx, sy = math.sin(kx*x), math.sin(ky*y)
    return (a*(4.-(1.+cx)*(1.+cy)), a*kx*sx*(1.+cy), a*ky*sy*(1.+cx),
            a*kx*kx*cx*(1.+cy), -a*kx*ky*sx*sy, a*ky*ky*cy*(1.+cx))


@njit(**_JIT)
def periodic_derivative(row, x, y, col):
    kx, ky = row[COEFF+1]*2.*math.pi, row[COEFF+2]*2.*math.pi
    cx, cy = math.cos(kx*x), math.cos(ky*y)
    sx, sy = math.sin(kx*x), math.sin(ky*y)
    if col == COEFF:
        return 1.-.25*(1.+cx)*(1.+cy), .25*kx*sx*(1.+cy), .25*ky*sy*(1.+cx)
    a = row[COEFF] * math.pi/2.
    if col == COEFF+1:
        return a*x*sx*(1.+cy), a*(sx+kx*x*cx)*(1.+cy), -a*ky*sy*x*sx
    return a*y*sy*(1.+cx), -a*kx*sx*y*sy, a*(sy+ky*y*cy)*(1.+cx)


@njit(**_JIT)
def odd_cosine(row, x, y, col):
    r = math.hypot(x, y)
    phi = math.atan2(y, x)
    f = fr = frr = fa = fra = faa = 0.
    for i in range(1, 17):
        j = COEFF+i-1
        c = row[j] if col < 0 else 1.*(col == j)
        f += c*r**i
        fr += i*c*r**(i-1)
        if i >= 2:
            frr += i*(i-1)*c*r**(i-2)
    radius = row[RADIUS]
    for i in range(int(row[COUNT])):
        j = COEFF+16+4*i
        a, p, b, c = row[j:j+4]
        if r == 0. and p == 0. and radius > 0.:
            if col < 0:
                f += a*math.cos(c)
            elif col == j:
                f += math.cos(c)
            elif col == j+3:
                f -= a*math.sin(c)
        if radius <= 0. or r == 0.:
            continue
        s = r/radius
        u = s**p
        angle = b*phi+c
        cs, sn = math.cos(angle), math.sin(angle)
        g, gr, grr = a*u, a*u*p/r, a*u*p*(p-1.)/r**2
        v, va, vaa = cs, -b*sn, -b*b*cs
        if col == j:
            g, gr, grr = u, u*p/r, u*p*(p-1.)/r**2
        elif col == j+1:
            q = math.log(s)
            g, gr, grr = g*q, gr*q+g/r, grr*q+(2*p-1)*g/r**2
        elif col == j+2:
            v, va, vaa = -sn*phi, -sn-b*cs*phi, -2*b*cs+b*b*sn*phi
        elif col == j+3:
            v, va, vaa = -sn, -b*cs, b*b*sn
        elif col == RADIUS:
            scale = -p/radius
            g, gr, grr = g*scale, gr*scale, grr*scale
        elif col >= 0:
            continue
        f += g*v
        fr += gr*v
        frr += grr*v
        fa += g*va
        fra += gr*va
        faa += g*vaa
    if r == 0.:
        return f, 0., 0., frr, 0., frr
    vx, vy = x/r, y/r
    mixed = fra/r-fa/r**2
    tangent = fr/r+faa/r**2
    return (f, fr*vx-fa*vy/r, fr*vy+fa*vx/r,
            frr*vx**2-2*mixed*vx*vy+tangent*vy**2,
            (frr-tangent)*vx*vy+mixed*(vx**2-vy**2),
            frr*vy**2+2*mixed*vx*vy+tangent*vx**2)
