"""Gradium 目录色散在指定波长下对应的轴向折射率多项式。"""

import numpy as np
from numpy.polynomial.polynomial import polyval


_POSITIONS = np.linspace(0.0, 1.0, 60)
_BASIS = np.vander(_POSITIONS, 12, increasing=True)


def fit_profile(reference_coefficients, sellmeier, wave_squared, reference_squared):
    """真机在含端点的 60 个等距位置计算色散，再做秩为 11 的拟合，参考波长也执行此步。"""
    reference_index = polyval(_POSITIONS, reference_coefficients)
    strengths, poles = np.split(polyval(reference_index, sellmeier.T), 2)
    correction = (wave_squared - reference_squared) * np.sum(
        strengths / (wave_squared - poles), axis=0
    )
    indices = np.sqrt(reference_index**2 + correction)
    coefficients, _, _, _ = np.linalg.lstsq(_BASIS, indices, rcond=1e-8)
    return coefficients
