"""一次同时施加全部公差的蒙特卡洛分析，重放 TDE 中按顺序生效的 SEED 和 STAT。"""

from dataclasses import dataclass
import math

import numpy as np
from scipy.special import ndtr, ndtri

from . import engine
from .criteria import Criterion, RayFailure


@dataclass(frozen=True)
class Statistics:
    traceable: int
    mean: float
    population_sd: float
    sample_sd: float
    best_trial: int
    worst_trial: int
    percentiles: dict


def statistics(values, *, higher_is_better=False):
    """原生报告舍弃无法追迹的试样；试样序号从 1 起，标准差分母为有效试样数。"""
    values = np.asarray(values, dtype=float)
    if values.ndim != 1:
        raise ValueError("expected a vector of trial values")
    indices = np.flatnonzero(np.isfinite(values))
    if not indices.size:
        return None
    data = values[indices]
    ordered = np.sort(data)
    n = len(data)
    levels = (90, 80, 50, 20, 10) if n >= 10 else ()
    if n >= 500:
        levels = (98, *levels, 2)
    fractions = {}
    for level in levels:
        k = n * (100 - level if higher_is_better else level) // 100
        fractions[level] = float((ordered[k-1] + ordered[k]) / 2)
    best, worst = (np.argmax, np.argmin) if higher_is_better else (np.argmin, np.argmax)
    return Statistics(n, float(data.mean()), float(data.std()), float(data.std(ddof=1)) if n > 1 else 0.,
                      int(indices[best(data)])+1, int(indices[worst(data)])+1, fractions)


def _draw(rng, minimum, maximum, distribution, sigma, size=None):
    u = rng.random(size)
    if distribution == "normal":
        x = ndtri(ndtr(-sigma) + u*(ndtr(sigma)-ndtr(-sigma))) / sigma
    elif distribution == "uniform":
        x = 2*u - 1.
    elif distribution == "parabolic":
        x = np.cbrt(2*u - 1.)
    else:
        raise NotImplementedError(f"unsupported Monte Carlo distribution {distribution!r}")
    return (minimum + maximum)/2 + x*(maximum - minimum)/2


@dataclass(frozen=True)
class MonteCarlo:
    """偏差列按 TDE 原始行号排列。values、compensators 和 deviations 各行为同一试样。"""

    nominal: float
    row_indices: tuple
    deviations: np.ndarray
    values: np.ndarray
    compensators: np.ndarray
    coefficients: dict
    statistics: Statistics | None


def monte_carlo(lens, runs, *, rows=None, criterion=None, compensation="paraxial", distribution="normal",
                sigma=2., seed=None, cycles=5):
    """逐个试样扰动、补偿、追迹。非零 SEED 从所在行起重置随机序列，并随试样编号递增。

    正态分布截断于给定上下限，抛物线分布在两端的概率较大。用户给定的 seed
    控制第一个 SEED 前的区段。无法追迹的试样保留为 NaN，可以按行检查其输入偏差。
    coefficients 按原始行号保存每个试样的实际 Zernike 面形系数；TEXI、TEZI 的偏差
    列分别报告单项系数的幅度上限和总 RMS，与原生数据查看器一致。
    """
    if not isinstance(runs, int) or isinstance(runs, bool) or runs < 1:
        raise ValueError("runs must be a positive integer")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or seed < 0):
        raise ValueError("seed must be a non-negative integer")
    if distribution not in ("normal", "uniform", "parabolic") or not math.isfinite(sigma) or not 0 < sigma <= 10:
        raise ValueError("invalid Monte Carlo distribution or normal truncation")
    criterion = criterion or Criterion()
    table = list(lens.tolerances if rows is None else rows)
    entries, controls = engine.plan(lens, table)
    settings = dict(criterion=criterion, compensation=compensation, controls=controls, cycles=cycles, absolute_compensators=True)
    if compensation == "paraxial":
        settings["reference"] = engine.focus_error(lens)
    nominal, shifts, settings["optimized_nominal"] = engine.evaluate(lens, **settings)
    reset = [(i, r.int1) for i, r in enumerate(table) if r.op == "SEED" and not r.ignored]
    if any(s < 0 for _, s in reset):
        raise ValueError("SEED must be non-negative")
    coefficients = {}
    for index, row, _, _ in entries:
        if row.op in ("TEXI", "TEZI"):
            if not 2 <= row.int3 <= row.int2 <= (37 if row.op == "TEXI" else 231):
                raise ValueError("invalid Zernike term range")
            coefficients[index] = np.empty((runs, row.int2 - row.int3 + 1))
    deviations = np.empty((runs, len(entries)))
    values = np.full(runs, np.nan)
    compensators = np.full((runs, len(shifts)), np.nan)
    base_rng = np.random.default_rng(seed)
    for trial in range(runs):
        rng = base_rng
        next_reset = 0
        changes = []
        for col, (index, row, wave, row_distribution) in enumerate(entries):
            while next_reset < len(reset) and reset[next_reset][0] < index:
                row_seed = reset[next_reset][1]
                rng = np.random.default_rng(row_seed + trial if row_seed else None)
                next_reset += 1
            kind, width = row_distribution or (distribution, sigma)
            if kind == "normal" and width <= 0:
                raise ValueError("STAT normal truncation must be positive")
            if index in coefficients:
                draws = _draw(rng, -1., 1., kind, width, coefficients[index].shape[1])
                value = abs(row.maximum)
                if row.op == "TEXI":
                    value *= wave * .0005 / math.sqrt(len(draws))
                    draws *= value
                else:
                    draws *= value / np.linalg.norm(draws)
                coefficients[index][trial] = draws
                changes.append((row, value, wave, draws))
            else:
                value = _draw(rng, row.minimum, row.maximum, kind, width)
                if row.op in ("TIRR", "TRLR", "TSDR", "TEDR", "TARR"):
                    changes.append((row, value, wave, rng.uniform(0., 360.)))
                elif row.op in ("TRLX", "TRLY"):
                    changes.append((row, value, wave, 0.))
                else:
                    changes.append((row, value, wave))
            deviations[trial, col] = value
        try:
            value, shifts, _ = engine.evaluate(lens, changes, monte_carlo=True, **settings)
        except RayFailure:
            continue
        values[trial], compensators[trial] = value, shifts
    return MonteCarlo(nominal, tuple(i for i, *_ in entries), deviations, values, compensators, coefficients,
                      statistics(values, higher_is_better=criterion.higher_is_better))
