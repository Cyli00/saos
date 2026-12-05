"""按光学量的单位逐值核对 OpticStudio 回放，包括全部压力变体。"""

import numpy as np


ABSOLUTE = {
    "mm": 1e-6,
    "um": 1e-3,
    "degree": 1e-6,
    "radian": 1e-8,
    "direction_cosine": 1e-8,
    "wave": 1e-6,
    "fraction": 1e-6,
    "percent": 1e-6,
}


def assert_reconciled(kind, actual, expected):
    """对有限标量或同形数组使用绝对下限和相对容差中较大者。"""
    actual, expected = (np.asarray(value, dtype=float) for value in (actual, expected))
    if actual.shape != expected.shape:
        raise AssertionError(f"{kind}: shape {actual.shape} differs from OpticStudio {expected.shape}")
    limit = np.maximum(ABSOLUTE[kind], 1e-6 * abs(expected))
    error = abs(actual - expected)
    failed = ~(np.isfinite(actual) & np.isfinite(expected) & (error <= limit))
    if failed.any():
        index = np.unravel_index(np.flatnonzero(failed)[0], expected.shape)
        raise AssertionError(f"{kind} at {index}: rtc {actual[index]}, OpticStudio {expected[index]}, "
                             f"absolute error {error[index]}, allowed {limit[index]}")
