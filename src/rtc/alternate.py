import numpy as np
from numba import njit

_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def step(c, mu, x, y, z, l, m, n):
    plane = -z / n
    x += plane * l
    y += plane * m
    d = n - c * (x * l + y * m)
    a = c * (x * x + y * y)
    disc = d * d - c * a
    if disc.real < 0.0:
        return x, y, z, l, m, n, plane, 1
    q = np.sqrt(disc)
    den = d + q
    t = a / den if den.real != 0.0 else 0.0 * a
    x += t * l
    y += t * m
    z = t * n
    refracted = 1.0 - mu * mu * (1.0 - q * q)
    if refracted.real < 0.0:
        return x, y, z, l, m, n, plane + t, 2
    delta = np.sqrt(refracted) - mu * q
    return x, y, z, mu * l - delta * c * x, mu * m - delta * c * y, mu * n + delta * (1.0 - c * z), plane + t, 0


@njit(**_JIT)
def tangent(c, mu, x, y, z, l, m, n, tangents, vertex, dc, index_before):
    h = 1e-20j
    for j in range(len(tangents)):
        u = tangents[j]
        r = step(c + h * dc[j], mu, x + h * u[0], y + h * u[1], z + h * (u[2] - vertex[j]), l + h * u[3], m + h * u[4], n + h * u[5])
        point_and_direction = r[:6]
        for k in range(6):
            u[k] = point_and_direction[k].imag / h.imag
        u[2] += vertex[j]
        u[6] += index_before * r[6].imag / h.imag
