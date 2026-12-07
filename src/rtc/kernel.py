from __future__ import annotations

import math
import os
import threading
from typing import NamedTuple

import numpy as np
from numba import config as _numba_config
from numba import njit, prange, set_num_threads

from . import alternate, freeform, grid_surface, grin, grin_integrator, native as _native_loader, polynomial_normal, ray_matrix, ruled_grating, sampled, surface_series
from .surface_layout import ROW

_NATIVE = _native_loader.load()
_NATIVE_MODES = (PLANE := 0, CONIC := 1, ASPHERE := 2, BRACKET := 3, ANAMORPHIC := 6)

PLANE, CONIC, ASPHERE, BRACKET, EXTRAPOLATED_INTERSECTION, DIFFRACT, ANAMORPHIC, CHEBYSHEV, ALTERNATE, REVERSE_SPHERE, RULED, ZONE_PLATE, ABCD, RETRO, POLYNOMIAL = range(15)
CX, KX, CY, KY = 0, 1, 2, 3
EVEN, XP, YP = 4, 12, 28
FOCAL, ORDER, NTERM, POWER_X, POWER_Y = range(44, 49)
HAS_EVEN, HAS_XY = 49, 50
INDEX_BEFORE, INDEX_AFTER = -grin.WIDTH, -grin.WIDTH-1
TANGENT = 7
PARALLEL_MIN_RAYS = 256

PARALLEL_LOCK = threading.Lock()
_threads = os.environ.get("RTC_THREADS")
if _threads:
    set_num_threads(max(1, min(int(_threads), _numba_config.NUMBA_NUM_THREADS)))
else:
    set_num_threads(max(1, _numba_config.NUMBA_NUM_THREADS - 2))

_JIT = dict(cache=True, error_model="numpy", nogil=True)


@njit(**_JIT)
def _max(a, b):
    if a != a or b != b:
        return math.nan
    return a if a >= b else b


@njit(**_JIT)
def _sag(row, x, y, series=True):
    cx, cy = row[CX], row[CY]
    a = (1.0 + row[KX]) * cx * cx
    b = (1.0 + row[KY]) * cy * cy
    x2, y2 = x * x, y * y
    S = math.sqrt(_max(1.0 - a * x2 - b * y2, 0.0))
    Q = 1.0 + S
    z = (cx * x2 + cy * y2) / Q
    if S > 0.0:
        zx = x * (2.0 * cx + z * a / S) / Q
        zy = y * (2.0 * cy + z * b / S) / Q
    else:
        zx = zy = 0.0
    grid = (series is not None and len(row) > ROW and row[HAS_XY] != 0.0
            and row[surface_series.BASIS] == grid_surface.GRID)
    if grid:
        grid_terms = grid_surface.evaluate(row, x, y, -1)
        z, zx, zy = z + grid_terms[0], zx + grid_terms[1], zy + grid_terms[2]
    if row[HAS_EVEN] != 0.0:
        r2 = x2 + y2
        power = 1.0
        for i in range(1, 9):
            alpha = row[EVEN + i - 1]
            if alpha != 0.0:
                z += alpha * power * r2
                zx += 2.0 * i * alpha * power * x
                zy += 2.0 * i * alpha * power * y
            power *= r2
    if grid and row[surface_series.COUNT] != 0.0:
        terms = surface_series._zernike(row, x, y, -1)
        z, zx, zy = z + terms[0], zx + terms[1], zy + terms[2]
    if row[HAS_XY] != 0.0 and not grid:
        if series is not None and len(row) > ROW:
            f, dx, dy = surface_series.gradient(row, x, y)
            z, zx, zy = z + f, zx + dx, zy + dy
            if row[HAS_XY] == 1:
                return z, zx, zy
        px = py = 1.0
        for i in range(1, 17):
            ax, by = row[XP + i - 1], row[YP + i - 1]
            if ax != 0.0:
                z += ax * px * x
                zx += i * ax * px
            if by != 0.0:
                z += by * py * y
                zy += i * by * py
            px *= x
            py *= y
    return z, zx, zy


@njit(**_JIT)
def _hessian(row, x, y, z, zx, zy, series=True):
    cx, cy = row[CX], row[CY]
    a = (1.0 + row[KX]) * cx * cx
    b = (1.0 + row[KY]) * cy * cy
    S = math.sqrt(_max(1.0 - a * x * x - b * y * y, 0.0))
    Q = 1.0 + S
    pz, px1, py1, pxx, pxy, pyy = _polynomial(row, x, y, series)
    bz, bzx, bzy = z - pz, zx - px1, zy - py1
    if S > 0.0:
        Sx, Sy = -a * x / S, -b * y / S
        S3 = S * S * S
        Sxx = -a / S - a * a * x * x / S3
        Sxy = -a * b * x * y / S3
        Syy = -b / S - b * b * y * y / S3
    else:
        Sx = Sy = Sxx = Sxy = Syy = 0.0
    zxx = (2.0 * cx - 2.0 * bzx * Sx - bz * Sxx) / Q
    zxy = (-bzy * Sx - bz * Sxy - bzx * Sy) / Q
    zyy = (2.0 * cy - 2.0 * bzy * Sy - bz * Syy) / Q
    return zxx + pxx, zxy + pxy, zyy + pyy


@njit(**_JIT)
def _polynomial(row, x, y, series=True):
    z = zx = zy = zxx = zxy = zyy = 0.0
    if row[HAS_EVEN] != 0.0:
        r2 = x * x + y * y
        f = f1 = f2 = 0.0
        power = 1.0
        lower = 0.0
        for i in range(1, 9):
            alpha = row[EVEN + i - 1]
            if alpha != 0.0:
                f += alpha * power * r2
                f1 += i * alpha * power
                f2 += i * (i - 1) * alpha * lower
            lower = power
            power *= r2
        z += f
        zx += 2.0 * x * f1
        zy += 2.0 * y * f1
        zxx += 2.0 * f1 + 4.0 * x * x * f2
        zxy += 4.0 * x * y * f2
        zyy += 2.0 * f1 + 4.0 * y * y * f2
    if row[HAS_XY] != 0.0:
        if series is not None and len(row) > ROW:
            f, dx, dy, dxx, dxy, dyy = surface_series.evaluate(row, x, y)
            z, zx, zy = z + f, zx + dx, zy + dy
            zxx, zxy, zyy = zxx + dxx, zxy + dxy, zyy + dyy
            if row[HAS_XY] == 1:
                return z, zx, zy, zxx, zxy, zyy
        px = py = 1.0
        qx = qy = 0.0
        for i in range(1, 17):
            ax, by = row[XP + i - 1], row[YP + i - 1]
            if ax != 0.0:
                z += ax * px * x
                zx += i * ax * px
                zxx += i * (i - 1) * ax * qx
            if by != 0.0:
                z += by * py * y
                zy += i * by * py
                zyy += i * (i - 1) * by * qy
            qx, qy = px, py
            px *= x
            py *= y
    return z, zx, zy, zxx, zxy, zyy


@njit(**_JIT)
def _sag_derivative(row, col, x, y, z, zx, zy, series=True):
    if series is not None and col >= ROW:
        return surface_series.derivative(row, col, x, y)
    if col >= XP:
        i = col - XP + 1 if col < YP else col - YP + 1
        u = x if col < YP else y
        lower = 1.0
        for _ in range(i - 1):
            lower *= u
        return lower * u, i * lower if col < YP else 0.0, i * lower if col >= YP else 0.0
    if col >= EVEN:
        i = col - EVEN + 1
        r2 = x * x + y * y
        lower = 1.0
        for _ in range(i - 1):
            lower *= r2
        return lower * r2, 2.0 * i * lower * x, 2.0 * i * lower * y
    cx, cy = row[CX], row[CY]
    a = (1.0 + row[KX]) * cx * cx
    b = (1.0 + row[KY]) * cy * cy
    x2, y2 = x * x, y * y
    S = math.sqrt(_max(1.0 - a * x2 - b * y2, 0.0))
    Q = 1.0 + S
    pz, px1, py1, _, _, _ = _polynomial(row, x, y, series)
    bz, bzx, bzy = z - pz, zx - px1, zy - py1
    dU = da = db = dcx = dcy = 0.0
    if col == CX:
        dU, da, dcx = x2, 2.0 * (1.0 + row[KX]) * cx, 1.0
    elif col == CY:
        dU, db, dcy = y2, 2.0 * (1.0 + row[KY]) * cy, 1.0
    elif col == KX:
        da = cx * cx
    else:
        db = cy * cy
    if not S > 0.0:
        return dU / Q, 0.0, 0.0
    dS = -(da * x2 + db * y2) / (2.0 * S)
    Sx, Sy = -a * x / S, -b * y / S
    dSx = -da * x / S + a * x * dS / (S * S)
    dSy = -db * y / S + b * y * dS / (S * S)
    dz = (dU - bz * dS) / Q
    f = dx = dy = 0.0
    if series is not None and len(row) > ROW and row[surface_series.BASIS] == surface_series.QBFS and col in (CY, KY):
        f, dx, dy = surface_series.derivative(row, col, x, y)
    return (f + dz, dx + (2.0 * dcx * x - dz * Sx - bz * dSx - bzx * dS) / Q,
            dy + (2.0 * dcy * y - dz * Sy - bz * dSy - bzy * dS) / Q)


@njit(**_JIT)
def _bracket_newton(row, x0, y0, z0, l, m, n, series=True):
    if n == 0.0:
        return math.nan
    t = -z0 / n
    ft = _sag(row, x0 + t * l, y0 + t * m, series)[0] - z0 - t * n
    if ft == 0.0:
        return t
    scale = _max(1.0, abs(t))
    step = 1e-3 * scale
    lo = hi = math.nan
    lo_pos = False
    bracketed = False
    pos = ft > 0
    for _ in range(80):
        a = t - step
        b = t + step
        fa = _sag(row, x0 + a * l, y0 + a * m, series)[0] - z0 - a * n
        fb = _sag(row, x0 + b * l, y0 + b * m, series)[0] - z0 - b * n
        if fa == 0.0:
            return a
        if (fa > 0) != pos:
            lo, hi, lo_pos, bracketed = a, t, not pos, True
            break
        if fb == 0.0:
            return b
        if (fb > 0) != pos:
            lo, hi, lo_pos, bracketed = t, b, pos, True
            break
        step *= 1.7
        if step > 1e6 * scale:
            break
    if not bracketed:
        return math.nan
    T = t
    zs, zx, zy = _sag(row, x0 + T * l, y0 + T * m, series)
    f = zs - (z0 + T * n)
    dF = zx * l + zy * m - n
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        tn = T - f / dF if dF != 0.0 else mid
        if not (lo < tn and tn < hi):
            tn = mid
        zs, zx, zy = _sag(row, x0 + tn * l, y0 + tn * m, series)
        fn = zs - (z0 + tn * n)
        if (fn > 0) == lo_pos:
            lo = tn
        else:
            hi = tn
        ta = T
        T = tn
        tol = 1e-14 * _max(1.0, abs(tn))
        if fn == 0.0 or abs(tn - ta) < tol or hi - lo < tol:
            break
        f = fn
        dF = zx * l + zy * m - n
    return T


@njit(**_JIT)
def _conic(c, k, x0, y0, z0, l, m, n):
    t1 = -z0 / n
    x = x0 + t1 * l
    y = y0 + t1 * m
    A = c * (l * l + m * m + (1.0 + k) * n * n)
    B = c * (x * l + y * m) - n
    C = c * (x * x + y * y)
    disc = B * B - A * C
    den = B + math.copysign(math.sqrt(_max(disc, 0.0)), B)
    t2 = -C / den if den != 0.0 else math.nan
    t = t1 + t2 if disc >= 0.0 else math.nan
    branch = 1.0 - (1.0 + k) * c * (t2 * n) >= -1e-12
    return t, disc < 0.0 or (math.isfinite(t) and branch)


@njit(**_JIT)
def _intersect(mode, row, x0, y0, z0, l, m, n, series=True):
    if mode in (PLANE, ANAMORPHIC) or (series is not None and mode in (ZONE_PLATE, ABCD, RETRO)):
        return -z0 / n if n != 0.0 else math.nan
    if mode == CONIC:
        t, ok = _conic(row[CY], row[KY], x0, y0, z0, l, m, n)
        return t if ok else _bracket_newton(row, x0, y0, z0, l, m, n, series)
    if mode == ASPHERE or (series is not None and mode in (CHEBYSHEV, ALTERNATE)):
        t, ok = _conic(row[CY], row[KY], x0, y0, z0, l, m, n)
        if ok and math.isfinite(t):
            T = t
            for _ in range(30):
                zs, zx, zy = _sag(row, x0 + T * l, y0 + T * m, series)
                dt = -(zs - (z0 + T * n)) / (zx * l + zy * m - n)
                T = T + dt
                if math.isfinite(dt) and abs(dt) < 1e-14 * _max(1.0, abs(T)):
                    return T
    return _bracket_newton(row, x0, y0, z0, l, m, n, series)


@njit(**_JIT)
def _clipped(ap, x, y):
    code = int(ap[0])
    if code == 0:
        return False
    dx = x - ap[3]
    dy = y - ap[4]
    a = ap[1]
    b = ap[2]
    r2 = dx * dx + dy * dy
    if code == 1 or code == 2 or code == 10:
        r2 *= ap[6]
    if code == 1:
        return r2 > b * b or r2 < a * a
    if code == 2:
        return a * a <= r2 and r2 < b * b
    if code == 3:
        n_arm = int(b)
        half = abs(a) * 0.5
        for k in range(n_arm):
            th = -2.0 * math.pi * k / n_arm
            ct = math.cos(th)
            st = math.sin(th)
            if ct * dx + st * dy >= 0.0 and abs(-st * dx + ct * dy) <= half:
                return True
        return False
    if code == 4 or code == 5:
        inside = abs(dx) <= a and abs(dy) <= b
        return not inside if code == 4 else inside
    if code == 6 or code == 7:
        q = (dx * dx) / (a * a) + (dy * dy) / (b * b) if a != 0.0 and b != 0.0 else math.inf
        return not (q < 1.0) if code == 6 else q <= 1.0
    r = ap[5]
    return 0.0 < r * r and r * r < r2


@njit(inline="always")
def _rotate(pose, x, y, z):
    return (pose[0, 0] * x + pose[0, 1] * y + pose[0, 2] * z,
            pose[1, 0] * x + pose[1, 1] * y + pose[1, 2] * z,
            pose[2, 0] * x + pose[2, 1] * y + pose[2, 2] * z)


@njit(**_JIT)
def _profile_seed(profile, j, start, end, lvar, lcol, lmult):
    p = profile.astype(np.complex128)
    for link in range(start, end):
        if lvar[link] == j and -grin.WIDTH < lcol[link] < 0:
            p[-lcol[link]] += 1e-24j*lmult[link]
    return p


@njit(**_JIT)
def _grin_arrival(p, controlled, X, Y, Z, L, M, N, T, dn, row,
                  pose, dposes, k, ptr, lvar, lcol, lmult):
    axial = -pose[2, 3]
    ray = grin_integrator.propagate(p, X, Y, Z, L, M, N, axial, controlled, row[CY], row[KY])
    n = grin.index_gradient(p, ray[0], ray[1], ray[2])[0]
    for j in range(T.shape[0]):
        h = 1e-24j
        seed = _profile_seed(p, j, ptr[k-1], ptr[k], lvar, lcol, lmult)
        dc = dk = 0.
        for link in range(ptr[k], ptr[k+1]):
            if lvar[link] == j:
                if lcol[link] == CY:
                    dc += lmult[link]
                if lcol[link] == KY:
                    dk += lmult[link]
        dz = -dposes[k, j, 2, 3] if dposes.size else 0.
        r = grin_integrator.propagate(seed, X+h*T[j, 0], Y+h*T[j, 1], Z+h*T[j, 2],
                                      L+h*T[j, 3], M+h*T[j, 4], N+h*T[j, 5], axial+h*dz,
                                      controlled, row[CY]+h*dc, row[KY]+h*dk)
        T[j, 6] += r[6].imag*1e24
        for q in range(6):
            T[j, q] = r[q].imag*1e24
        dn[j] = grin.index_gradient(seed, r[0], r[1], r[2])[0].imag*1e24
    return ray[0], ray[1], ray[2], ray[3], ray[4], ray[5], ray[6], n


@njit(**_JIT)
def _walk(system, last, arrive, stop_on_tir, X, Y, Z, L, M, N, T, dvz, ptr, lvar, lcol, lmult, i, out, out_t, slot):
    mode, rows, apertures, vz, nafter, mirror, sign, index, n0, lam = system[:10]
    series = True if isinstance(rows, tuple) else None
    P = T.shape[0]
    has_links = lvar.size > 0
    if has_links:
        ez, ex, ey, ef, ephi, egx, egy = np.zeros((7, P))
    else:
        ez = ex = ey = ef = ephi = egx = egy = T[:0, 0]
    wavefront = isinstance(rows, tuple) and out.shape[2] > TANGENT
    wave_correction = 0.
    c_phase = lam / (2.0 * math.pi)
    has_grin = len(system) == 13
    dn_cur = np.zeros(P) if has_grin else T[:0, 0]
    dn_next = np.zeros(P) if has_grin else T[:0, 0]
    n_cur = n0
    opl = 0.0
    error = 0
    vig = 0
    for k in range(last + 1):
        if isinstance(rows, tuple):
            pool, offsets = rows
            row = pool[offsets[k]:offsets[k + 1]]
        else:
            row = rows[k]
        kind = mode[k]
        if len(system) >= 12:
            poses, dposes = system[10:12]
            pose = poses[k]
            if has_grin:
                profiles, controlled = system[12]
                dn_cur[:] = 0.
                if k > 0 and profiles[k-1, 0] != 0.:
                    X, Y, Z, L, M, N, path, n_cur = _grin_arrival(
                        profiles[k-1], controlled, X, Y, Z, L, M, N, T, dn_cur, row,
                        pose, dposes, k, ptr, lvar, lcol, lmult)
                    if not math.isfinite(path):
                        return math.nan, math.nan, index[k], vig
                    opl += path
                    n_cur *= sign[k-1]
            for j in range(P):
                dx, dy, dz = _rotate(pose, T[j, 0], T[j, 1], T[j, 2])
                dl, dm, dn = _rotate(pose, T[j, 3], T[j, 4], T[j, 5])
                if dposes.size:
                    dp = dposes[k, j]
                    ax, ay, az = _rotate(dp, X, Y, Z)
                    al, am, an = _rotate(dp, L, M, N)
                    dx, dy, dz = dx + ax + dp[0, 3], dy + ay + dp[1, 3], dz + az + dp[2, 3]
                    dl, dm, dn = dl + al, dm + am, dn + an
                T[j, 0], T[j, 1], T[j, 2] = dx, dy, dz
                T[j, 3], T[j, 4], T[j, 5] = dl, dm, dn
            X, Y, Z = _rotate(pose, X, Y, Z)
            X, Y, Z = X + pose[0, 3], Y + pose[1, 3], Z + pose[2, 3]
            L, M, N = _rotate(pose, L, M, N)
            zl = Z
        else:
            zl = Z - vz[k]
        qfree = isinstance(rows, tuple) and len(row) > ROW and row[surface_series.BASIS] == freeform.QFREE
        extended_intersection = isinstance(rows, tuple) and kind == EXTRAPOLATED_INTERSECTION
        intercept = row
        if extended_intersection or qfree:
            intercept = row.copy()
            if qfree:
                intercept[surface_series.BASIS] = freeform.QFREE_INTERCEPT
            else:
                intercept[surface_series.EXTRAPOLATE] = 1.
        reverse = isinstance(rows, tuple) and kind == REVERSE_SPHERE
        if reverse:
            ratio = abs(n_cur / nafter[k])
            if P > 0:
                dc = np.zeros(P)
                for link in range(ptr[k], ptr[k+1]):
                    if lcol[link] == CY:
                        dc[lvar[link]] += lmult[link]
                alternate.tangent(row[CY], ratio, X, Y, zl, L, M, N, T, dvz[k], dc, abs(n_cur))
            X, Y, zl, L, M, N, t, status = alternate.step(row[CY], ratio, X, Y, zl, L, M, N)
            if status:
                error = index[k]
        else:
            t = _intersect(kind, intercept, X, Y, zl, L, M, N, series)
        if not math.isfinite(t):
            if i < 0:
                return math.nan, math.nan, index[k], vig
            return X, Y, index[k], vig
        if k > 0:
            opl += abs(n_cur) * t
        if not reverse:
            X += t * L
            Y += t * M
            zl += t * N
        Z = zl if len(system) >= 12 else zl + vz[k]
        if isinstance(rows, tuple) and kind == CHEBYSHEV and (abs(X) > row[surface_series.OFFSET_X] or abs(Y) > row[surface_series.OFFSET_Y]):
            if i >= 0:
                out[i, k, 0], out[i, k, 1], out[i, k, 2] = X, Y, zl
                out[i, k, 3], out[i, k, 4], out[i, k, 5] = L * sign[k], M * sign[k], N * sign[k]
                out[i, k, 6] = opl
            return math.nan, math.nan, 2, vig
        if vig == 0 and apertures[k, 0] != 0.0 and _clipped(apertures[k], X, Y):
            vig = index[k]
        plate = isinstance(rows, tuple) and kind == ZONE_PLATE
        projection = 1.
        if isinstance(rows, tuple) and kind == RULED and row[surface_series.BASIS] == ruled_grating.grating.ELLIPTICAL2:
            projection = abs(nafter[k])
        focal = row[FOCAL]
        lens = kind == ANAMORPHIC or (kind == PLANE and focal != 0.0)
        zs = zx = zy = 0.0
        if not lens and not reverse:
            zs, zx, zy = _sag(row, X, Y, series)
        ix, iy = (0.0, 0.0) if lens or kind == PLANE else (zx, zy)
        normal_x, normal_y = X, Y
        phase_x, phase_y = X, Y
        shear = 0.
        if isinstance(rows, tuple) and kind == DIFFRACT and row[surface_series.BASIS] == grid_surface.GRID:
            shear = row[surface_series.OBSCURATION]
            phase_x, phase_y = X+shear*L/N, Y+shear*M/N
        if plate:
            ix = iy = 0.
        if P > 0 and not reverse:
            iz = zs
            if isinstance(rows, tuple) and len(row) > ROW and row[surface_series.BASIS] == grid_surface.GRID and kind != DIFFRACT:
                grid = grid_surface.parts(row, X, Y, -1)
                ix += grid[7]-grid[1]
                iy += grid[8]-grid[2]
            if extended_intersection or qfree:
                iz, ix, iy = _sag(intercept, X, Y, series)
            if has_links:
                ez[:], ex[:], ey[:], ef[:], ephi[:], egx[:], egy[:] = 0., 0., 0., 0., 0., 0., 0.
                for link in range(ptr[k], ptr[k + 1]):
                    j, col, scale = lvar[link], lcol[link], lmult[link]
                    if col < 0:
                        continue
                    if isinstance(rows, tuple) and kind == RULED:
                        phase, gx, gy = ruled_grating.derivative(row, col, X, Y, True)
                        factor = scale * row[ORDER]
                        ephi[j] += factor * phase
                        egx[j] += factor * projection * gx
                        egy[j] += factor * projection * gy
                    if isinstance(rows, tuple) and kind == ABCD:
                        continue
                    if col == FOCAL:
                        ef[j] += scale
                    elif kind == ANAMORPHIC and col == POWER_X:
                        egx[j] += scale
                    elif kind == ANAMORPHIC and col == POWER_Y:
                        egy[j] += scale
                    elif kind == DIFFRACT and col >= ROW:
                        if col == surface_series.OBSCURATION and row[surface_series.BASIS] == grid_surface.GRID:
                            grid = grid_surface.parts(row, phase_x, phase_y, -1)
                            phase = (grid[7]*L+grid[8]*M)/N
                            gx, gy = (grid[3]*L+grid[6]*M)/N, (grid[4]*L+grid[5]*M)/N
                        else:
                            phase, gx, gy = surface_series.derivative(row, col, phase_x, phase_y)
                        factor = scale * row[ORDER]
                        ephi[j] += factor * phase
                        egx[j] += factor * gx
                        egy[j] += factor * gy
                    else:
                        dz, dzx, dzy = _sag_derivative(row, col, X, Y, zs, zx, zy, series)
                        if extended_intersection or qfree:
                            dz = _sag_derivative(intercept, col, X, Y, iz, ix, iy, series)[0]
                        if kind != PLANE:
                            ez[j] += scale * dz
                        ex[j] += scale * dzx
                        ey[j] += scale * dzy
            Ft = ix * L + iy * M - N
            if abs(Ft) < 1e-14:
                Ft = 1e-14
            for j in range(P):
                local = T[j, 2] - dvz[k, j]
                ax = T[j, 0] + t * T[j, 3]
                ay = T[j, 1] + t * T[j, 4]
                az = local + t * T[j, 5]
                rhs = ix * ax + iy * ay - az
                if has_links and not plate:
                    rhs += ez[j]
                dt = -rhs / Ft
                if k > 0:
                    T[j, 6] += abs(n_cur) * dt
                T[j, 0] = ax + L * dt
                T[j, 1] = ay + M * dt
                T[j, 2] = az + N * dt + dvz[k, j]
        plate_step = 0.
        if plate:
            plate_step = zs/N
            X += plate_step*L
            Y += plate_step*M
            zl += zs
            Z += zs
            if k > 0:
                opl += abs(n_cur)*plate_step
            for j in range(P):
                dh = zx*T[j, 0]+zy*T[j, 1]+(ez[j] if has_links else 0.)
                dt = (dh-plate_step*T[j, 5])/N
                T[j, 0] += dt*L+plate_step*T[j, 3]
                T[j, 1] += dt*M+plate_step*T[j, 4]
                T[j, 2] += dh
                if k > 0:
                    T[j, 6] += abs(n_cur)*dt
        if arrive and k == last:
            return X, Y, error, vig
        incident_l, incident_m, incident_n = L, M, N
        ux = uy = s = w = 0.
        normal_d = T[:0, :2]
        if isinstance(rows, tuple) and kind == POLYNOMIAL:
            zx, zy, normal_d = polynomial_normal.slopes(
                row[XP:FOCAL], XP, X, Y, zl, L, M, N, T, dvz[k], ptr[k], ptr[k+1], lvar, lcol, lmult)
            if not math.isfinite(zx) or not math.isfinite(zy):
                return math.nan, math.nan, index[k], vig
        n2 = nafter[k]
        if has_grin:
            profiles, controlled = system[12]
            dn_next[:] = 0.
            if profiles[k, 0] != 0.:
                p = profiles[k]
                n2 = grin.interface_index(p, X, Y, zl)*sign[k]
                if not math.isfinite(n2) or n2 == 0.:
                    return math.nan, math.nan, index[k], vig
                for j in range(P):
                    seed = _profile_seed(p, j, ptr[k], ptr[k+1], lvar, lcol, lmult)
                    dn_next[j] = grin.interface_index(seed, X+1e-24j*T[j, 0], Y+1e-24j*T[j, 1],
                                                      zl+1e-24j*T[j, 2]).imag*1e24
        if isinstance(rows, tuple) and kind == ABCD:
            X, Y, L, M, N = ray_matrix.apply(row, X, Y, L, M, N, n_cur, n2, T, ptr[k], ptr[k+1], lvar, lcol, lmult)
        if isinstance(rows, tuple) and kind == RETRO and mirror[k]:
            L, M, N = -L, -M, -N
            for j in range(P):
                T[j, 3], T[j, 4], T[j, 5] = -T[j, 3], -T[j, 4], -T[j, 5]
        elif reverse or (isinstance(rows, tuple) and len(row) > ROW and row[surface_series.BASIS] == sampled.SPLINE
                       and row[surface_series.EXTRAPOLATE] and X == 0. and Y == 0.):
            pass
        elif lens:
            px = row[POWER_X] if kind == ANAMORPHIC else 1.0 / focal
            py = row[POWER_Y] if kind == ANAMORPHIC else 1.0 / focal
            ux = (n_cur * L / N - X * px) / n2
            uy = (n_cur * M / N - Y * py) / n2
            w = math.sqrt(ux * ux + uy * uy + 1.0)
            s = -1.0 if n2 < 0.0 else 1.0
            if P > 0:
                for j in range(P):
                    local = n_cur * (T[j, 3] * N - L * T[j, 5]) / (N * N) - T[j, 0] * px
                    local2 = n_cur * (T[j, 4] * N - M * T[j, 5]) / (N * N) - T[j, 1] * py
                    if has_links:
                        local += X * (px * px * ef[j] - egx[j])
                        local2 += Y * (py * py * ef[j] - egy[j])
                    dux, duy = local / n2, local2 / n2
                    dw = (ux * dux + uy * duy) / w
                    T[j, 3] = s * (dux / w - ux * dw / (w * w))
                    T[j, 4] = s * (duy / w - uy * dw / (w * w))
                    T[j, 5] = -s * dw / (w * w)
            L, M, N = s * ux / w, s * uy / w, s / w
        else:
            w = math.sqrt(zx * zx + zy * zy + 1.0)
            f = -1.0 if -zx * L - zy * M + N > 0.0 else 1.0
            nx, ny, nz = -f * zx / w, -f * zy / w, f / w
            n1 = abs(n_cur)
            n_out = abs(n2)
            root = 1.0 if mirror[k] else -1.0
            Ax, Ay, Az = n1 * L, n1 * M, n1 * N
            diffractive = isinstance(rows, tuple) and row[NTERM] > 0.0 and row[ORDER] != 0.0
            gx = gy = gn = gxx = gxy = gyy = path_x = path_y = 0.0
            gyx = 0.
            grid_wave = False
            if diffractive:
                if kind == RULED:
                    phi, gx, gy, gxx, gxy, gyy = ruled_grating.evaluated(row, X, Y, True)
                else:
                    phi, gx, gy, gxx, gxy, gyy = surface_series.evaluate(row, phase_x, phase_y)
                factor = row[ORDER]
                phi *= factor
                factor *= projection
                gx, gy = gx*factor, gy*factor
                gxx, gxy, gyy = gxx*factor, gxy*factor, gyy*factor
                if kind == RULED and P:
                    path_x = ruled_grating.phase(row, X+1e-24j, Y)[0].imag * 1e24 * row[ORDER]
                    path_y = ruled_grating.phase(row, X, Y+1e-24j)[0].imag * 1e24 * row[ORDER]
                else:
                    path_x, path_y = gx, gy
                gyx = gxy
                if P and row[surface_series.BASIS] == grid_surface.GRID:
                    grid = grid_surface.parts(row, phase_x, phase_y, -1)
                    gyx = grid[6]*factor
                    path_x, path_y = grid[7]*factor, grid[8]*factor
                opl += c_phase * phi
                grid_wave = wavefront and row[surface_series.BASIS] == grid_surface.GRID
                if grid_wave:
                    wave_correction -= c_phase*phi
                gn = gx * nx + gy * ny
                Ax += c_phase * (gx - gn * nx)
                Ay += c_phase * (gy - gn * ny)
                Az -= c_phase * gn * nz
            an = Ax * nx + Ay * ny + Az * nz
            disc = an * an - (Ax * Ax + Ay * Ay + Az * Az) + n_out * n_out
            tir = disc < 0.0 and not mirror[k]
            R = math.sqrt(_max(disc, 0.0))
            sk = -an + root * R
            if P > 0:
                zxx, zxy, zyy = _hessian(row, normal_x, normal_y, zs, zx, zy, series)
                zyx = freeform.normal_cross(row, X, Y) if qfree else zxy
                if isinstance(rows, tuple) and len(row) > ROW and row[surface_series.BASIS] == grid_surface.GRID and kind != DIFFRACT:
                    grid = grid_surface.parts(row, X, Y, -1)
                    zyx += grid[6]-grid[4]
                for j in range(P):
                    dx, dy = T[j, 0], T[j, 1]
                    if plate:
                        dt = (T[j, 2]-dvz[k, j]-plate_step*T[j, 5])/N
                        dx -= L*dt+plate_step*T[j, 3]
                        dy -= M*dt+plate_step*T[j, 4]
                    dzx = zxx * dx + zyx * dy
                    dzy = zxy * dx + zyy * dy
                    if has_links:
                        dzx += ex[j]
                        dzy += ey[j]
                    if isinstance(rows, tuple) and kind == POLYNOMIAL:
                        dzx, dzy = normal_d[j]
                    dw = (zx * dzx + zy * dzy) / w
                    dnx = f * (-dzx / w + zx * dw / (w * w))
                    dny = f * (-dzy / w + zy * dw / (w * w))
                    dnz = -f * dw / (w * w)
                    dAx, dAy, dAz = n1 * T[j, 3], n1 * T[j, 4], n1 * T[j, 5]
                    if has_grin:
                        dAx += dn_cur[j]*L
                        dAy += dn_cur[j]*M
                        dAz += dn_cur[j]*N
                    if diffractive:
                        if shear:
                            dx += shear*(T[j, 3]-L*T[j, 5]/N)/N
                            dy += shear*(T[j, 4]-M*T[j, 5]/N)/N
                        dgx, dgy = gxx*dx + gyx*dy, gxy*dx + gyy*dy
                        dop = path_x * dx + path_y * dy
                        if has_links:
                            dgx += egx[j]
                            dgy += egy[j]
                            dop += ephi[j]
                        T[j, 6] += c_phase * dop
                        if grid_wave:
                            T[j, 7] -= c_phase*dop
                        dgn = dgx * nx + gx * dnx + dgy * ny + gy * dny
                        dAx += c_phase * (dgx - dgn * nx - gn * dnx)
                        dAy += c_phase * (dgy - dgn * ny - gn * dny)
                        dAz -= c_phase * (dgn * nz + gn * dnz)
                    dan = dAx * nx + Ax * dnx + dAy * ny + Ay * dny + dAz * nz + Az * dnz
                    dR = 0.0
                    if R > 0.0:
                        dR = (an * dan - Ax * dAx - Ay * dAy - Az * dAz) / R
                        if has_grin:
                            dR += n_out*dn_next[j]/R
                    ds = -dan + root * dR
                    T[j, 3] = (dAx + ds * nx + sk * dnx) / n_out
                    T[j, 4] = (dAy + ds * ny + sk * dny) / n_out
                    T[j, 5] = (dAz + ds * nz + sk * dnz) / n_out
                    if has_grin:
                        f_index = dn_next[j]/(n_out*n_out)
                        T[j, 3] -= (Ax+sk*nx)*f_index
                        T[j, 4] -= (Ay+sk*ny)*f_index
                        T[j, 5] -= (Az+sk*nz)*f_index
            if has_grin and profiles[k, 0] != 0. and not mirror[k] and not tir:
                inv = 1./w
                ux, uy, uz = -zx*inv, -zy*inv, inv
                if kind != BRACKET and row[KY] == 0.:
                    ux, uy, uz = -row[CY]*X, -row[CY]*Y, 1.-row[CY]*zl
                vertex = abs(nafter[k])
                for ratio in (n1/vertex, vertex/n_out):
                    q = L*ux+M*uy+N*uz
                    discriminant = 1.-ratio*ratio*(1.-q*q)
                    if discriminant < 0.:
                        tir = True
                    shift = math.copysign(math.sqrt(_max(0., discriminant)), q)-ratio*q
                    L, M, N = ratio*L+shift*ux, ratio*M+shift*uy, ratio*N+shift*uz
            else:
                L = (Ax + sk * nx) / n_out
                M = (Ay + sk * ny) / n_out
                N = (Az + sk * nz) / n_out
            if diffractive and grid_wave:
                px, py = X+shear*L/N, Y+shear*M/N
                grid = grid_surface.parts(row, px, py, -1)
                scale = c_phase*row[ORDER]
                wave_correction += scale*grid[0]
                for j in range(P):
                    dx = T[j, 0] + shear*(T[j, 3]-L*T[j, 5]/N)/N
                    dy = T[j, 1] + shear*(T[j, 4]-M*T[j, 5]/N)/N
                    T[j, 7] += scale*(grid[7]*dx+grid[8]*dy)
                for link in range(ptr[k], ptr[k+1]):
                    col = lcol[link]
                    if col < 0:
                        continue
                    if col == surface_series.OBSCURATION:
                        value = (grid[7]*L+grid[8]*M)/N
                    else:
                        value = grid_surface.parts(row, px, py, col)[0]
                    T[lvar[link], 7] += scale*lmult[link]*value
            if isinstance(rows, tuple) and kind == ALTERNATE:
                L, M, N = -L, -M, -N
                for j in range(P):
                    T[j, 3], T[j, 4], T[j, 5] = -T[j, 3], -T[j, 4], -T[j, 5]
            if tir and stop_on_tir:
                error = -index[k]
        if P and has_links:
            for link in range(ptr[k], ptr[k+1]):
                col = lcol[link]
                if col != INDEX_BEFORE and col != INDEX_AFTER:
                    continue
                j = lvar[link]
                dn1 = lmult[link] if col == INDEX_BEFORE else 0.
                dn2 = lmult[link] if col == INDEX_AFTER else 0.
                if k:
                    T[j, 6] += math.copysign(1., n_cur)*dn1*(t+plate_step)
                if lens:
                    du = (dn1*incident_l/incident_n - dn2*ux)/n2
                    dv = (dn1*incident_m/incident_n - dn2*uy)/n2
                    dw = (ux*du + uy*dv)/w
                    T[j, 3] += s*(du/w - ux*dw/(w*w))
                    T[j, 4] += s*(dv/w - uy*dw/(w*w))
                    T[j, 5] -= s*dw/(w*w)
                elif not mirror[k]:
                    dl = (dn1/n_cur)*abs(n_cur/n2)*incident_l - (dn2/n2)*L
                    dm = (dn1/n_cur)*abs(n_cur/n2)*incident_m - (dn2/n2)*M
                    dn = (dn1/n_cur)*abs(n_cur/n2)*incident_n - (dn2/n2)*N
                    correction = (L*dl + M*dm + N*dn)/(N - L*zx - M*zy)
                    T[j, 3] += dl + correction*zx
                    T[j, 4] += dm + correction*zy
                    T[j, 5] += dn - correction
        n_cur = n2
        if i >= 0:
            sg = sign[k]
            out[i, k, 0] = X
            out[i, k, 1] = Y
            out[i, k, 2] = zl
            out[i, k, 3] = L * sg
            out[i, k, 4] = M * sg
            out[i, k, 5] = N * sg
            out[i, k, 6] = opl
            if wavefront:
                out[i, k, 7] = wave_correction
            place = slot[k]
            if place >= 0:
                for j in range(P):
                    out_t[i, place, j, 0] = T[j, 0]
                    out_t[i, place, j, 1] = T[j, 1]
                    out_t[i, place, j, 2] = T[j, 2] - dvz[k, j]
                    out_t[i, place, j, 3] = T[j, 3] * sg
                    out_t[i, place, j, 4] = T[j, 4] * sg
                    out_t[i, place, j, 5] = T[j, 5] * sg
                    out_t[i, place, j, 6] = T[j, 6]
                    if wavefront:
                        out_t[i, place, j, 7] = T[j, 7]
        if error != 0:
            return X, Y, error, vig
    return X, Y, error, vig


@njit(**_JIT)
def _no_links(system, P):
    S = system[0].size
    return (np.zeros((S, P)), np.zeros(S + 1, np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0),
            np.zeros((0, 0, TANGENT)), np.zeros((0, 0, 0, TANGENT)), np.zeros(0, np.int64))


@njit(**_JIT)
def _aim_position(system, stop, x0, y0, z0, l, m, n, tx, ty, cap, links):
    dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot = links
    T = np.zeros((2, TANGENT))
    for _ in range(60):
        T[:] = 0.0
        T[0, 0] = 1.0
        T[1, 1] = 1.0
        sx, sy, _, _ = _walk(system, stop, True, False, x0, y0, z0, l, m, n, T, dvz, ptr, lvar, lcol, lmult, -1, hole2, hole3, slot)
        hx = sx - tx
        hy = sy - ty
        if not (math.isfinite(hx) and math.isfinite(hy)):
            break
        if _max(abs(hx), abs(hy)) < 1e-13:
            break
        jxx, jyx, jxy, jyy = T[0, 0], T[0, 1], T[1, 0], T[1, 1]
        det = jxx * jyy - jxy * jyx
        if abs(det) < 1e-14:
            det = 1e-14
        dx = (-hx * jyy + hy * jxy) / det
        dy = (-hy * jxx + hx * jyx) / det
        step = _max(abs(dx), abs(dy))
        s = cap / step if step > cap else 1.0
        x0 = x0 + s * dx
        y0 = y0 + s * dy
    return x0, y0


@njit(parallel=True, **_JIT)
def _aim_positions_parallel(system, stop, x0, y0, z0, l, m, n, tx, ty, cap, ox, oy):
    links = _no_links(system, 2)
    for i in prange(x0.size):
        ox[i], oy[i] = _aim_position(system, stop, x0[i], y0[i], z0[i], l[i], m[i], n[i], tx[i], ty[i], cap, links)


@njit(**_JIT)
def _aim_positions_serial(system, stop, x0, y0, z0, l, m, n, tx, ty, cap, ox, oy):
    links = _no_links(system, 2)
    for i in range(x0.size):
        ox[i], oy[i] = _aim_position(system, stop, x0[i], y0[i], z0[i], l[i], m[i], n[i], tx[i], ty[i], cap, links)


@njit(**_JIT)
def _direction_hit(system, stop, x0, y0, z0, ux, uy, T, dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot):
    w = math.sqrt(ux * ux + uy * uy + 1.0)
    w3 = w * w * w
    T[:] = 0.0
    T[0, 3], T[0, 4], T[0, 5] = 1.0 / w - ux * ux / w3, -ux * uy / w3, -ux / w3
    T[1, 3], T[1, 4], T[1, 5] = -ux * uy / w3, 1.0 / w - uy * uy / w3, -uy / w3
    sx, sy, _, _ = _walk(system, stop, True, False, x0, y0, z0, ux / w, uy / w, 1.0 / w, T, dvz, ptr, lvar, lcol, lmult, -1, hole2, hole3, slot)
    return sx, sy


@njit(**_JIT)
def _aim_newton(system, stop, x0, y0, z0, ux, uy, tx, ty, trust, T, dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot):
    sx, sy = _direction_hit(system, stop, x0, y0, z0, ux, uy, T, dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot)
    fx, fy = sx - tx, sy - ty
    best = _max(abs(fx), abs(fy))
    bx, by = ux, uy
    for _ in range(6):
        norm = _max(abs(fx), abs(fy))
        if norm < 1e-13:
            return ux, uy, True
        if norm < best:
            best, bx, by = norm, ux, uy
        jxx, jyx, jxy, jyy = T[0, 0], T[0, 1], T[1, 0], T[1, 1]
        det = jxx * jyy - jxy * jyx
        if abs(det) < 1e-18:
            return bx, by, False
        px = -(jyy * fx - jxy * fy) / det
        py = -(jxx * fy - jyx * fx) / det
        lim = min(1.0, trust / _max(_max(abs(px), abs(py)), 1e-18))
        accepted = False
        for _ in range(8):
            cx, cy = ux + lim * px, uy + lim * py
            sx, sy = _direction_hit(system, stop, x0, y0, z0, cx, cy, T, dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot)
            gx, gy = sx - tx, sy - ty
            if _max(abs(gx), abs(gy)) < norm:
                accepted = True
                break
            lim *= 0.5
        if not accepted:
            return bx, by, False
        ux, uy, fx, fy = cx, cy, gx, gy
    if _max(abs(fx), abs(fy)) < 1e-10:
        return ux, uy, True
    return bx, by, False


@njit(**_JIT)
def _aim_direction(system, stop, x0, y0, z0, ux, uy, tx, ty, links):
    dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot = links
    T = np.zeros((2, TANGENT))
    s = 0.0
    ds = 0.125
    while s < 1.0 - 1e-12:
        step = min(ds, 1.0 - s)
        nx, ny, ok = _aim_newton(system, stop, x0, y0, z0, ux, uy, (s + step) * tx, (s + step) * ty, 0.02,
                                 T, dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot)
        if ok:
            ux, uy, s = nx, ny, s + step
            ds = min(ds * 1.6, 0.25)
            continue
        ds *= 0.5
        if ds < 1e-3:
            return ux, uy, False
    return ux, uy, True


@njit(parallel=True, **_JIT)
def _aim_directions_parallel(system, stop, x0, y0, z0, ux, uy, tx, ty, ox, oy, ok):
    links = _no_links(system, 2)
    for i in prange(x0.size):
        ox[i], oy[i], ok[i] = _aim_direction(system, stop, x0[i], y0[i], z0[i], ux[i], uy[i], tx[i], ty[i], links)


@njit(**_JIT)
def _aim_directions_serial(system, stop, x0, y0, z0, ux, uy, tx, ty, ox, oy, ok):
    links = _no_links(system, 2)
    for i in range(x0.size):
        ox[i], oy[i], ok[i] = _aim_direction(system, stop, x0[i], y0[i], z0[i], ux[i], uy[i], tx[i], ty[i], links)


@njit(**_JIT)
def _one(i, system, last, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig):
    T = seed[i]
    if seed.shape[1] > 0:
        T = T.copy()
    _, _, e, v = _walk(system, last, False, True, x0[i], y0[i], z0[i], d[i, 0], d[i, 1], d[i, 2], T, dvz, ptr, lvar, lcol, lmult, i, out, out_t, slot)
    error[i] = e
    vig[i] = v


@njit(parallel=True, **_JIT)
def _trace_parallel(system, last, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig):
    for i in prange(x0.size):
        _one(i, system, last, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig)


@njit(**_JIT)
def _trace_serial(system, last, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig):
    for i in range(x0.size):
        _one(i, system, last, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig)


@njit(**_JIT)
def _hits(system, stop, x0, y0, z0, d, ox, oy):
    dvz, ptr, lvar, lcol, lmult, hole2, hole3, slot = _no_links(system, 0)
    T = np.zeros((0, TANGENT))
    for i in range(x0.size):
        ox[i], oy[i], _, _ = _walk(system, stop, True, False, x0[i], y0[i], z0[i], d[i, 0], d[i, 1], d[i, 2], T, dvz, ptr, lvar, lcol, lmult, -1, hole2, hole3, slot)


@njit(**_JIT)
def _sag_rows(row, x, y, z, zx, zy):
    for i in range(x.size):
        z[i], zx[i], zy[i] = _sag(row, x[i], y[i])


@njit(**_JIT)
def _intersect_rows(mode, row, x0, y0, z0, l, m, n, out):
    for i in range(x0.size):
        out[i] = _intersect(mode, row, x0[i], y0[i], z0[i], l[i], m[i], n[i])


@njit(**_JIT)
def _clipped_rows(ap, x, y, out):
    for i in range(x.size):
        out[i] = _clipped(ap, x[i], y[i])


_NO_POSE_DERIVATIVES = np.empty((0, 0, 3, 4))


class Packed(NamedTuple):

    mode: np.ndarray
    P: np.ndarray | tuple[np.ndarray, np.ndarray]
    AP: np.ndarray
    vz: np.ndarray
    nafter: np.ndarray
    mirror: np.ndarray
    sign: np.ndarray
    index: np.ndarray
    n0: float
    wavelength_mm: float
    stop: int
    poses: np.ndarray | None = None
    pose_derivatives: np.ndarray | None = None

    profiles: np.ndarray | None = None
    error_controlled: bool = False

    def local_surface(self, k, *, diffraction=True):
        span = slice(k, k+1)
        if isinstance(self.P, tuple):
            values, offsets = self.P
            coeffs = values[offsets[k]:offsets[k+1]]
            if not diffraction:
                coeffs = coeffs.copy()
                coeffs[ORDER] = 0.0
            rows = (coeffs, np.array([0, len(coeffs)], dtype=np.int64))
        else:
            rows = self.P[span]
        return Packed(self.mode[span], rows, self.AP[span], np.zeros(1), self.nafter[span], self.mirror[span],
                      self.sign[span], self.index[span], self.nafter[k-1] if k else self.n0, self.wavelength_mm, -1)

    @property
    def system(self):
        common = (self.mode, self.P, self.AP, self.vz, self.nafter, self.mirror, self.sign, self.index, self.n0, self.wavelength_mm)
        if self.poses is None:
            return common
        posed = common + (self.poses, _NO_POSE_DERIVATIVES if self.pose_derivatives is None else self.pose_derivatives)
        return posed if self.profiles is None else posed + ((self.profiles, self.error_controlled),)


class Tangents(NamedTuple):

    seed: np.ndarray
    dvz: np.ndarray
    ptr: np.ndarray
    lvar: np.ndarray
    lcol: np.ndarray
    lmult: np.ndarray
    slot: np.ndarray


def _can_native(packed: Packed, wavefront: bool = False) -> bool:
    if _NATIVE is None or wavefront or packed.profiles is not None or isinstance(packed.P, tuple):
        return False
    if packed.P.ndim != 2 or packed.P.shape[1] != ROW:
        return False
    return bool(np.all((packed.mode <= BRACKET) | (packed.mode == ANAMORPHIC)))


def _c_f64(a):
    return a if (isinstance(a, np.ndarray) and a.dtype == np.float64 and a.flags.c_contiguous) else np.ascontiguousarray(a, dtype=np.float64)


def _c_i64(a):
    return a if (isinstance(a, np.ndarray) and a.dtype == np.int64 and a.flags.c_contiguous) else np.ascontiguousarray(a, dtype=np.int64)


def _c_u8(a):
    return a if (isinstance(a, np.ndarray) and a.dtype == np.bool_ and a.flags.c_contiguous) else np.ascontiguousarray(a, dtype=np.bool_)


def _rays(*arrays):
    out = []
    for a in arrays:
        if isinstance(a, np.ndarray) and a.dtype == np.float64 and a.flags.c_contiguous:
            out.append(a.ravel())
        else:
            out.append(np.ascontiguousarray(np.asarray(a, dtype=np.float64)).ravel())
    return out


def trace(packed: Packed, x0, y0, z0, d, tangents: Tangents | None = None, *, wavefront=False, out_mode: int = 1):
    x0, y0, z0 = _rays(x0, y0, z0)
    d = _c_f64(d).reshape(-1, 3)
    n_ray, S = x0.size, packed.mode.size
    if _can_native(packed, wavefront):
        poses = None if packed.poses is None else _c_f64(packed.poses)
        dposes = None if packed.pose_derivatives is None else _c_f64(packed.pose_derivatives)
        if tangents is None:
            return _NATIVE.trace(
                _c_i64(packed.mode), _c_f64(packed.P), _c_f64(packed.AP), _c_f64(packed.vz),
                _c_f64(packed.nafter), _c_u8(packed.mirror), _c_f64(packed.sign), _c_i64(packed.index),
                float(packed.n0), float(packed.wavelength_mm), poses, dposes, S - 1, out_mode,
                x0, y0, z0, d, None, None, None, None, None, None, None, 0,
            )
        seed, dvz, ptr, lvar, lcol, lmult, slot = tangents
        seed = _c_f64(seed)
        n_slots = int(slot.max(initial=-1)) + 1
        return _NATIVE.trace(
            _c_i64(packed.mode), _c_f64(packed.P), _c_f64(packed.AP), _c_f64(packed.vz),
            _c_f64(packed.nafter), _c_u8(packed.mirror), _c_f64(packed.sign), _c_i64(packed.index),
            float(packed.n0), float(packed.wavelength_mm), poses, dposes, S - 1, 1,
            x0, y0, z0, d, seed, _c_f64(dvz), _c_i64(ptr), _c_i64(lvar), _c_i64(lcol), _c_f64(lmult), _c_i64(slot), n_slots,
        )
    width = TANGENT + int(wavefront)
    out = np.full((n_ray, S, width), np.nan)
    error = np.zeros(n_ray, np.int64)
    vig = np.zeros(n_ray, np.int64)
    if tangents is None:
        seed = np.zeros((n_ray, 0, width))
        dvz, ptr, lvar, lcol, lmult = np.zeros((S, 0)), np.zeros(S + 1, np.int64), np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0)
        slot = np.full(S, -1, np.int64)
        out_t = np.zeros((n_ray, 0, 0, TANGENT))
    else:
        seed, dvz, ptr, lvar, lcol, lmult, slot = tangents
        seed = np.ascontiguousarray(np.asarray(seed, dtype=np.float64))
        if wavefront:
            seed = np.pad(seed, ((0, 0), (0, 0), (0, 1)))
        out_t = np.full((n_ray, int(slot.max(initial=-1)) + 1, seed.shape[1], width), np.nan)
    args = (packed.system, S - 1, x0, y0, z0, d, seed, dvz, ptr, lvar, lcol, lmult, out, out_t, slot, error, vig)
    if n_ray >= PARALLEL_MIN_RAYS:
        with PARALLEL_LOCK:
            _trace_parallel(*args)
    else:
        _trace_serial(*args)
    if out_mode == 2:
        out = out[:, -1, :]
    elif out_mode == 3:
        out = out[:, [0, -1], :]
    return out, error, vig, (None if tangents is None else out_t)


def aim_positions(packed: Packed, x0, y0, z0, d, tx, ty, scale: float):
    x0, y0, z0, tx, ty = _rays(x0, y0, z0, tx, ty)
    d = _c_f64(d).reshape(-1, 3)
    cap = 0.25 * max(float(scale), 1.0)
    if _can_native(packed):
        poses = None if packed.poses is None else _c_f64(packed.poses)
        return _NATIVE.aim_positions(
            _c_i64(packed.mode), _c_f64(packed.P), _c_f64(packed.AP), _c_f64(packed.vz),
            _c_f64(packed.nafter), _c_u8(packed.mirror), _c_f64(packed.sign), _c_i64(packed.index),
            float(packed.n0), float(packed.wavelength_mm), poses, int(packed.stop),
            x0, y0, z0, d, tx, ty, cap,
        )
    ox, oy = np.empty(x0.size), np.empty(x0.size)
    args = (packed.system, packed.stop, x0, y0, z0, np.ascontiguousarray(d[:, 0]), np.ascontiguousarray(d[:, 1]),
            np.ascontiguousarray(d[:, 2]), tx, ty, cap, ox, oy)
    if x0.size >= PARALLEL_MIN_RAYS:
        with PARALLEL_LOCK:
            _aim_positions_parallel(*args)
    else:
        _aim_positions_serial(*args)
    return ox, oy


def aim_directions(packed: Packed, x0, y0, z0, ux, uy, tx, ty):
    x0, y0, z0, ux, uy, tx, ty = _rays(x0, y0, z0, ux, uy, tx, ty)
    if _can_native(packed):
        poses = None if packed.poses is None else _c_f64(packed.poses)
        return _NATIVE.aim_directions(
            _c_i64(packed.mode), _c_f64(packed.P), _c_f64(packed.AP), _c_f64(packed.vz),
            _c_f64(packed.nafter), _c_u8(packed.mirror), _c_f64(packed.sign), _c_i64(packed.index),
            float(packed.n0), float(packed.wavelength_mm), poses, int(packed.stop),
            x0, y0, z0, ux, uy, tx, ty,
        )
    ox, oy, ok = np.empty(x0.size), np.empty(x0.size), np.zeros(x0.size, np.bool_)
    args = (packed.system, packed.stop, x0, y0, z0, ux, uy, tx, ty, ox, oy, ok)
    if x0.size >= PARALLEL_MIN_RAYS:
        with PARALLEL_LOCK:
            _aim_directions_parallel(*args)
    else:
        _aim_directions_serial(*args)
    return ox, oy, ok


def stop_hits(packed: Packed, x0, y0, z0, d):
    x0, y0, z0 = _rays(x0, y0, z0)
    d = _c_f64(d).reshape(-1, 3)
    if _can_native(packed):
        poses = None if packed.poses is None else _c_f64(packed.poses)
        return _NATIVE.stop_hits(
            _c_i64(packed.mode), _c_f64(packed.P), _c_f64(packed.AP), _c_f64(packed.vz),
            _c_f64(packed.nafter), _c_u8(packed.mirror), _c_f64(packed.sign), _c_i64(packed.index),
            float(packed.n0), float(packed.wavelength_mm), poses, int(packed.stop),
            x0, y0, z0, d,
        )
    ox, oy = np.empty(x0.size), np.empty(x0.size)
    _hits(packed.system, packed.stop, x0, y0, z0, d, ox, oy)
    return ox, oy


def sag(row, x, y):
    x, y = np.broadcast_arrays(np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64))
    shape = x.shape
    fx, fy = _rays(x, y)
    if _NATIVE is not None and len(row) == ROW:
        z, zx, zy = _NATIVE.sag(_c_f64(row), fx, fy)
        return z.reshape(shape), zx.reshape(shape), zy.reshape(shape)
    z, zx, zy = np.empty(fx.size), np.empty(fx.size), np.empty(fx.size)
    _sag_rows(row, fx, fy, z, zx, zy)
    return z.reshape(shape), zx.reshape(shape), zy.reshape(shape)


def intersect(mode: int, row, x0, y0, z0, l, m, n):
    x0, y0, z0, l, m, n = _rays(x0, y0, z0, l, m, n)
    out = np.empty(x0.size)
    if len(row) > ROW and row[surface_series.BASIS] == freeform.QFREE:
        row = row.copy()
        row[surface_series.BASIS] = freeform.QFREE_INTERCEPT
    elif mode == EXTRAPOLATED_INTERSECTION:
        row = row.copy()
        row[surface_series.EXTRAPOLATE] = 1.
    _intersect_rows(int(mode), row, x0, y0, z0, l, m, n, out)
    if mode == ZONE_PLATE:
        out += sag(row, x0+out*l, y0+out*m)[0]/n
    return out


def clipped(ap, x, y):
    x, y = np.broadcast_arrays(np.asarray(x, dtype=np.float64), np.asarray(y, dtype=np.float64))
    shape = x.shape
    fx, fy = _rays(x, y)
    if _NATIVE is not None:
        return _NATIVE.clipped(_c_f64(ap), fx, fy).reshape(shape)
    out = np.zeros(fx.size, np.bool_)
    _clipped_rows(ap, fx, fy, out)
    return out.reshape(shape)
