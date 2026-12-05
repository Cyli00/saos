"""Fringe、Standard 和 Annular 波前分解，以列主元 QR 法拟合离散光瞳。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np
from scipy.linalg import lstsq
from scipy.special import eval_jacobi, roots_legendre

from ..registry import register
from .wavefront import samples, untilted


@lru_cache(maxsize=2)
def _modes(fringe):
    modes = []
    if fringe:
        for order in range(6):
            for m in range(order, -1, -1):
                n = 2 * order - m
                modes.append((n, m))
                if m:
                    modes.append((n, -m))
        modes.append((12, 0))
    else:
        for n in range(21):
            for m in range(n % 2, n + 1, 2):
                if m:
                    first = m if len(modes) % 2 else -m
                    modes.extend(((n, first), (n, -first)))
                else:
                    modes.append((n, 0))
    return tuple(modes)


@lru_cache(maxsize=128)
def _annular_recurrence(m, epsilon):
    # 在 r² 上按 r^(2m) 加权正交化。高斯节点对 20 阶以内的径向多项式乘积精确积分。
    nodes, weights = roots_legendre(24)
    t = (1 + epsilon**2 + nodes * (1 - epsilon**2)) / 2
    weight = weights * t**m / 2
    initial = np.sqrt(weight.sum())
    last, current, beta = 0., np.ones_like(t) / initial, 0.
    steps = []
    for _ in range((20 - m) // 2):
        alpha = np.sum(weight * t * current**2)
        new = (t - alpha) * current - beta * last
        scale = np.sqrt(np.sum(weight * new**2))
        steps.append((alpha, beta, scale))
        last, current, beta = current, new / scale, scale
    return initial, steps


def _basis(x, y, modes, fringe, epsilon):
    r, theta = np.hypot(x, y), np.arctan2(y, x)
    t = r * r
    columns = np.empty((x.size, len(modes)))
    radial = {}
    for j, (n, signed) in enumerate(modes):
        m = abs(signed)
        if (n, m) not in radial:
            if epsilon:
                scale, steps = _annular_recurrence(m, epsilon)
                last, current = 0., r**m / scale
                for alpha, beta, scale in steps[:(n - m) // 2]:
                    last, current = current, ((t - alpha) * current - beta * last) / scale
                value = current * np.sqrt(2 if m else 1)
            else:
                value = r**m * eval_jacobi((n - m) // 2, 0, m, 2*t - 1)
                if not fringe:
                    value *= np.sqrt((n + 1) * (2 if m else 1))
            radial[n, m] = value
        angle = np.sin(m * theta) if signed < 0 else np.cos(m * theta)
        columns[:, j] = radial[n, m] * angle
    return columns


@dataclass
class Fit:
    coefficients: np.ndarray
    rays: dict[int, float]
    fitted: dict[int, float]


def _strehl(variance):
    estimate = np.exp(-4 * np.pi**2 * variance)
    return estimate if estimate >= 0.1 else 0.


def _statistics(chief, centroid):
    variance = float(np.var(centroid))
    return {-5: float(np.std(chief)), -4: np.sqrt(variance), -3: variance, -2: _strehl(variance)}


def fit(system, hx=0., hy=0., *, kind="standard", size=64, terms=37, epsilon=0., subaperture=(0., 0., 1.), vertex=False, experimental=False):
    """拟合像面光瞳；系数单位为波。rays 为采样统计，fitted 为系数在整个圆或圆环上的积分。"""
    if kind not in ("fringe", "standard", "annular"):
        raise ValueError("unknown Zernike type")
    fringe = kind == "fringe"
    if not 1 <= terms <= (37 if fringe else 231):
        raise ValueError("Zernike term out of range")
    if not 0 <= epsilon < 1:
        raise ValueError("obscuration must be in [0, 1)")
    epsilon = epsilon if kind == "annular" else 0.
    x, y, w = samples(system, hx, hy, size, subaperture=subaperture, vertex=vertex, experimental=experimental)
    ok = np.isfinite(w)
    x, y, w = x[ok], y[ok], w[ok]
    centered = untilted(x, y, w)
    rays = _statistics(w, centered)
    rays.update({-8: np.ptp(centered), -7: np.ptp(w), -6: np.sqrt(np.mean(w**2))})
    modes = _modes(fringe)[:terms]
    active = np.hypot(x, y) >= epsilon
    if active.sum() < terms:
        raise ValueError("not enough transmitted pupil samples for the requested fit")
    if active.sum() * terms > 16_000_000:
        raise NotImplementedError("Zernike fit exceeds the supported matrix size")
    basis = _basis(x[active], y[active], modes, fringe, epsilon)
    coeff, _, rank, _ = lstsq(basis, w[active], cond=np.sqrt(np.finfo(float).eps), lapack_driver="gelsy")
    if rank < terms:
        raise NotImplementedError("ill-conditioned pupil fit: reduce the maximum term or increase pupil sampling")
    residual = w.copy()
    residual[active] -= basis @ coeff
    rays.update({-1: np.sqrt(np.mean(residual**2)), 0: np.max(abs(residual))})
    power = coeff**2
    if fringe:
        power /= [(n + 1) * (2 if m else 1) for n, m in modes]
    variance = power[3:].sum()
    fitted = {-5: np.sqrt(power[1:].sum()), -4: np.sqrt(variance), -3: variance, -2: _strehl(variance)}
    return Fit(coeff, rays, fitted)


def group_values(request, terms):
    """相邻且设置相同的 ZERN 行以组内最高项拟合一次。"""
    samp, field, kind, epsilon, vertex, _ = request.data
    if samp not in range(1, 8) or field not in range(1, len(request.lens.fields) + 1):
        raise ValueError("ZERN requires sampling 1–7 and a valid field number")
    if kind not in (0, 1, 2) or vertex not in (0, 1):
        raise ValueError("ZERN type must be 0, 1 or 2 and vertex must be 0 or 1")
    if not terms or min(terms) < -8 or max(terms) > (37 if kind == 0 else 231):
        raise ValueError("ZERN term out of range")
    system = request.system(request.int2)
    fx, fy = request.lens.fields[int(field) - 1][:2]
    sx, sy = system._field_scale()
    result = fit(system, fx/sx if sx else 0., fy/sy if sy else 0.,
                 kind=("fringe", "standard", "annular")[int(kind)], size=16 << int(samp),
                 terms=37 if kind == 0 else max(11, max(terms)), epsilon=epsilon if kind == 2 else 0.,
                 vertex=bool(vertex), experimental=True)
    return [result.rays[term] if term <= 0 else result.coefficients[term - 1] for term in terms]

@register("ZERN", summary="Zernike coefficient or ray statistic; Term, Wave, Samp, Field, Type, Epsilon, Vertex")
def operand(request):
    """单独一行 ZERN 的拟合项数由该行决定。"""
    return group_values(request, [request.int1])[0]
