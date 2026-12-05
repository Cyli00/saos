"""逐光瞳点的偏振椭圆、Jones 瞳与极分解；视场和光瞳坐标均归一化。"""

from dataclasses import dataclass

import numpy as np

from ..polarization import _basis, polarization_trace


@dataclass(frozen=True)
class PupilMap:
    ex: np.ndarray
    ey: np.ndarray
    intensity: np.ndarray
    phase_difference_deg: np.ndarray
    major: np.ndarray
    minor: np.ndarray
    orientation_deg: np.ndarray
    valid: np.ndarray


def pupil_map(system, px, py, hx=0., hy=0., *, surface=-1, polarization=None, catalog=None):
    """指定 Jones 态在局部 xy 上的投影；强度由投影的横向分量计算。surface 是从零起的 RayBlock 面列。"""
    result = polarization_trace(system, px, py, hx, hy, catalog=catalog, polarization=polarization)
    x, y = result.field[:, surface, :2].T
    major, minor, angle = result.ellipse(surface)
    phase = (np.rad2deg(np.angle(x) - np.angle(y)) + 180) % 360 - 180
    idx = result.rays.surface_index[surface]
    valid = ((result.rays.error == 0) | (abs(result.rays.error) > idx)) & ((result.rays.vig == 0) | (result.rays.vig > idx))
    return PupilMap(abs(x), abs(y), abs(x)**2 + abs(y)**2, phase, major, minor, angle, valid)


@dataclass(frozen=True)
class JonesPupil:
    local_xyz: np.ndarray
    transverse: np.ndarray
    diattenuation: np.ndarray
    retardance_deg: np.ndarray
    valid: np.ndarray


def jones_pupil(system, px, py, hx=0., hy=0., *, surface=-1, catalog=None):
    """两种单位输入对应的局部三维复场，另在出射面按同一轴参考投影为 2×2 Jones 矩阵。

    二向衰减用主强度透过率的差与和之比，延迟为极分解酉矩阵的本征相位差（0–180 度）。
    退化通道的延迟无定义，返回 NaN。近法向各向异性膜的基底依赖实际入射态，无单一线性算子。
    """
    result = polarization_trace(system, px, py, hx, hy, catalog=catalog)
    i = result.rays.surface_index[surface]
    valid = ((result.rays.error == 0) | (abs(result.rays.error) > i)) & ((result.rays.vig == 0) | (result.rays.vig > i))
    if not np.all(result.linear[valid, surface]):
        raise NotImplementedError("no input-independent Jones matrix for this near-normal anisotropic coating")
    direction = np.column_stack([v[:, surface] for v in (result.rays.l, result.rays.m, result.rays.n)]) * system.items[surface].sign
    s, p = _basis(direction, system.lens.polarization.axis)
    field = np.where(valid[:, None, None], result.basis_fields[:, surface], np.nan)
    matrix = np.stack((s, p), axis=1) @ field
    u, amplitudes, vh = np.linalg.svd(matrix[valid])
    tmax, tmin = (amplitudes ** 2).T
    diatt = np.full(len(field), np.nan)
    diatt[valid] = np.divide(tmax - tmin, tmax + tmin, out=np.full_like(tmax, np.nan), where=tmax > 0)
    eigen = np.linalg.eigvals(u @ vh)
    phase = np.abs(np.angle(eigen[:, 0] / eigen[:, 1], deg=True))
    retardance = np.full(len(field), np.nan)
    retardance[valid] = np.where(tmin > np.finfo(float).eps ** 2 * tmax, phase, np.nan)
    return JonesPupil(field, matrix, diatt, retardance, valid)
