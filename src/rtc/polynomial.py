"""按总度排序的二维多项式及其梯度。"""

from numba import njit


@njit(cache=True, nogil=True, error_model="numpy")
def xy(terms, x, y, radius):
    u, v = x / radius, y / radius
    col, degree = 0, 1
    z = gx = gy = 0.0
    while col < len(terms):
        homogeneous = terms[col]
        du = dv = 0.0
        v_power = 1.0
        for j in range(1, degree + 1):
            coefficient = terms[col + j] if col + j < len(terms) else 0.0
            du = du * u + homogeneous
            dv = dv * u + coefficient * j * v_power
            v_power *= v
            homogeneous = homogeneous * u + coefficient * v_power
        z += homogeneous
        gx += du / radius
        gy += dv / radius
        col += degree + 1
        degree += 1
    return z, gx, gy
