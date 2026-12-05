"""在评价函数中读取 OpticStudio 公差分析结果。RTC_ZEMAX_CONFIGS 可指定原生配置目录。"""

import copy
import os
from pathlib import Path
import struct

from ..registry import register
from .criteria import Criterion
from .engine import sensitivity


class _CombinedCriterion(Criterion):
    def residuals(self, lens):
        import numpy as np

        from ..tools import update_editor

        residuals = []
        for config in range(1, lens.num_configs + 1):
            trial = copy.deepcopy(lens)
            trial.current_config = config
            update_editor(trial)
            residuals.append(super().residuals(trial))
        return np.concatenate(residuals) / np.sqrt(lens.num_configs)


def sab_variance(nominal_variance, diagonal, linear, cross):
    """由 CODE V 的 ABC 系数求单场 SAB 残差（波平方）。cross 为上三角的非对角项。"""
    import numpy as np

    diagonal, linear, cross = (np.asarray(a, dtype=float) for a in (diagonal, linear, cross))
    if (diagonal.ndim != 1 or linear.shape != diagonal.shape or
            cross.shape != (len(diagonal) * (len(diagonal) - 1) // 2,) or
            not np.isfinite(nominal_variance) or nominal_variance < 0 or np.any(diagonal < 0) or
            not all(np.isfinite(v).all() for v in (diagonal, linear, cross))):
        raise ValueError("invalid SAB variance coefficients")
    mean = nominal_variance + diagonal.sum() / 3
    spread = 4 / 45 * (diagonal @ diagonal) + (linear @ linear + cross @ cross) / 3
    return float(mean + 2 * np.sqrt(spread))


def tolerance_result(lens, file, configuration, last_conf=1):
    """从 24.1 的 TOP 读取准则、采样、视场和补偿方式，计算一次灵敏度统计。"""
    if not 0 <= file <= 999 or int(configuration) != configuration or not -2 <= configuration <= lens.num_configs:
        raise ValueError("invalid TOLR file or configuration number")
    directory = Path(os.environ.get("RTC_ZEMAX_CONFIGS", Path.home() / "Documents" / "Zemax" / "Configs"))
    path = directory / (f"TOLR{file:03d}.TOP" if file else "TOP.CFG")
    try:
        with path.open("rb") as stream:
            data = stream.read(2232)
    except FileNotFoundError as exc:
        raise NotImplementedError(f"TOLR needs the saved tolerance settings at {path}") from exc
    if len(data) != 2231 or struct.unpack_from("<I", data)[0] != 1008:
        raise NotImplementedError(f"unrecognized tolerance settings format in {path}")

    def integer(offset):
        return struct.unpack_from("<i", data, offset)[0]

    if integer(36) == 4:
        return 0., 0., 0.
    criterion = {0: "spot", 1: "spot_x", 2: "spot_y", 3: "wavefront", 5: "geometric_mtf_average",
                 11: "boresight"}.get(integer(36))
    compensation = {0: "optimize", 1: "paraxial", 2: "none"}.get(integer(60))
    fields = {0: "y", 1: "xy", 2: "user"}.get(integer(44))
    change = {0: "linear", 1: "rss"}.get(integer(1164))
    if not all((criterion, compensation, fields, change)) or integer(88) or integer(628):
        raise NotImplementedError("unsupported TOLR criterion, compensation, fields, change or aiming setting")
    criterion_type = Criterion
    if lens.num_configs > 1:
        from ..thermal import resolve
        from ..tools import update_editor

        selected = last_conf if configuration == -2 else (integer(96) if configuration == 0 else configuration)
        if selected < 1:
            if compensation != "none" or fields != "user":
                raise NotImplementedError("combined TOLR requires user-defined fields and no compensator")
            criterion_type = _CombinedCriterion
            selected = 1
        elif selected > lens.num_configs:
            raise ValueError("saved TOLR configuration is outside the lens")
        lens = copy.deepcopy(lens)
        lens.current_config = int(selected)
        lens.surfaces = resolve(lens, int(selected)).surfaces
        update_editor(lens)
    settings = criterion_type(criterion, integer(48) + 1, fields, struct.unpack_from("<d", data, 64)[0])
    result = sensitivity(lens, criterion=settings, compensation=compensation, change=change, cycles=integer(28) or 5)
    return -result.rss if settings.higher_is_better else result.rss, result.nominal, result.estimated


@register("TOLR", reconciled=True, summary="Tolerance sensitivity change, nominal or estimated criterion from a saved TOP")
def tolr(request):
    """Int1 选择变化量、名义值、预计值；Int2 选择 TOP 文件，Data1 选择结构。"""
    if request.int1 not in (0, 1, 2):
        raise ValueError("TOLR Data must be 0, 1 or 2")
    lens = getattr(request.source, "lens", request.lens)
    return tolerance_result(lens, request.int2, request.data[0])[request.int1]


def hyld_supported(item) -> bool:
    """HYLD 只同原生结果对过均匀折射的标准面和偶次非球面。"""
    return not item.reflect and item.type in ("STANDARD", "EVENASPH")


@register("HYLD", reconciled=True, summary="High manufacturing yield penalty for a ray at a refracting surface")
def hyld(request):
    """折射界面的加工敏感度，Int1 面号，Int2 波长，Data1–4 为视场及光瞳坐标。"""
    import numpy as np

    from ..trace import trace

    system = request.system(request.int2 or 1)
    k = next((i for i, item in enumerate(system.items) if item.index == request.int1), None)
    if k is None:
        raise ValueError("invalid HYLD surface number")
    item = system.items[k]
    if not hyld_supported(item):
        raise NotImplementedError("HYLD requires a homogeneous refracting standard or even asphere surface")
    before, after = abs(system.n_before(k)), abs(item.n_after)
    if before == after:
        return 0.
    hx, hy, px, py = request.data[:4]
    ray = trace(system, px, py, hx, hy)
    if ray.error[0] and abs(ray.error[0]) <= item.index:
        raise ValueError("HYLD ray failed before the requested surface")
    _, gx, gy = item.shape.sag(ray.x[:, k], ray.y[:, k])
    normal = np.array([-np.ravel(gx)[0], -np.ravel(gy)[0], 1.])
    direction = np.array([ray.l[0, k], ray.m[0, k], ray.n[0, k]])
    sin_angle = np.linalg.norm(np.cross(normal, direction)) / np.linalg.norm(normal)
    sin2 = min(1., (sin_angle * max(1., after / before))**2)
    primary = request.system(0)
    contrast = abs(abs(primary.items[k].n_after) - abs(primary.n_before(k)))
    return contrast * sin2 / (1. + np.sqrt(1. - sin2))
