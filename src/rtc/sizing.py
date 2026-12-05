"""几何追迹计算自动半口径，供镜头工具和编辑器重算共用。"""

import math

import numpy as np

NON_ROTATIONAL_GRIN = frozenset(("GRINSUR4", "GRINSUR5", "GRINSUR8", "GRINSUR9", "GRINSU10", "GRINSU12"))

NON_ROTATIONAL_TYPES = ("BICONIC", "BICONICX", "BICONICZ", "TOROIDAL", "TILTSURF", "XPOLYNOM", "IRREGULA", "CONJUGAT",
                        "FZERNSAG", "SZERNSAG", "AZERNSAG", "PARAX_XY", "TOROGRAT", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "CHEBYSHV", "QFREEFORM", "OFFAXISCF", "BINARY_1", "DGRATING", "FZERNPHA",
                        "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2", "GRID_SAG", "GRID_PHA", "POLYNOMI", "PERIODIC",
                        "ODDCOSIN", "CFRESNEL", "GEN_FRES", "ABCDSURF")


def _widen_to_rim(local, trace, wave: int, hx: float, hy: float, px, py) -> None:
    """用这些光瞳方向的光线加宽 local（各面径向高度）；追迹失败的光线缩小光瞳重试。"""
    for retry in range(20):
        scale = 1.0 - 0.05 * retry
        hx, hy, px, py = np.broadcast_arrays(hx, hy, px, py)
        block = trace(wave, hx, hy, scale * px, scale * py)
        for k, index in enumerate(block.surface_index):
            # 后面的面失败不能抹掉前面已经到达的交点；失败面及其后不计。
            ok = (block.error == 0) | (np.abs(block.error) > index)
            radius = np.hypot(block.x[:, k], block.y[:, k])
            valid = ok & np.isfinite(radius)
            if valid.any():
                local[k] = max(local[k], float(radius[valid].max()))
        failed = block.error != 0
        if not failed.any():
            return
        hx, hy, px, py = hx[failed], hy[failed], px[failed], py[failed]


def auto_semi_diameters(system, lens, waves: int, trace) -> dict[int, float]:
    """按 SDMA 的采样与余量求半口径。
    旋转对称且没有视场渐晕时，快速模式只需物理视场方向上的两条边缘光线。
    其余情形沿子午方向开始，嵌套加倍方位角，所有面累计最大值增长不超过 0.01% 时停止。
    慢速模式至少 32 个方位。非旋转对称的 GRIN 面型最多采样 128 个方位。
    追迹失败的光线按 0.05 的光瞳步长缩小，最多 19 次；各面在失败前的交点仍有效。
    面孔径不影响自动半口径：iris 带 6 mm 圆孔时面 1 报 7.221506，与去掉所有面孔径的 iris_no_apertures 逐面相同。
    """
    parts = lens.raw.get("SDMA", "SDMA 0 1 0").split()[1:]
    if len(parts) != 3:
        raise ValueError("SDMA 应包含百分比、快速模式开关、毫米余量三列")
    percent, fast, margin = map(float, parts)
    if not all(math.isfinite(x) for x in (percent, fast, margin)) or fast not in (0.0, 1.0):
        raise ValueError("SDMA 余量必须有限，快速模式开关须为 0 或 1")
    sx, sy = system._field_scale()
    types = {s.type.upper() for s in lens.surfaces}
    asymmetric_grin = bool(types & NON_ROTATIONAL_GRIN)
    rotational = not system.has_pose and not asymmetric_grin and types.isdisjoint(NON_ROTATIONAL_TYPES)
    best = np.zeros(len(system.items))
    physical = np.array([it.type != "COORDBRK" for it in system.items])
    if (system.has_pose and not system.finite_object and lens.aperture_type == "EPD" and lens.field_type == "ANGLE"
            and any(x == y == 0 and (not lens.vignetting or not any(lens.vignetting[i]))
                    for i, (x, y, _) in enumerate(lens.fields))
            and system.stop is not None and all(it.type == "COORDBRK" for it in system.items[:system.stop])):
        stop = system.items[system.stop]
        pose = stop.launch_pose()
        cosine = abs(pose[2, 2])
        if (stop.type == "STANDARD" and not stop.surface.curvature and not stop.surface.semi_fixed
                and 1e-12 < cosine < 1. and np.linalg.norm(pose[:2, 3]) < 1e-12):
            # 轴上圆瞳在倾斜平面上的长半轴；重合的坐标断点没有物理口径。
            best[system.stop] = .5 * lens.aperture_value / cosine
    if fast and rotational and not np.any(lens.vignetting):
        xy = np.array([(x, y) for x, y, _ in lens.fields])
        normalized = xy / [sx or 1., sy or 1.]
        length = np.hypot(*xy.T)
        unit = xy / np.where(length, length, 1.)[:, None]
        unit[length == 0] = (0, 1)
        hx, hy = np.repeat(normalized, 2, axis=0).T
        px, py = np.stack((unit, -unit), axis=1).reshape(-1, 2).T
        for wave in range(1, waves + 1):
            _widen_to_rim(best, trace, wave, hx, hy, px, py)
    else:
        counts = (2, 4, 8, 16, 32, 64, 128)
        if system.has_pose:
            counts = (1, *counts)
        elif not asymmetric_grin:
            counts = (*counts, 256)
        for x, y, _ in lens.fields:
            hx, hy = x / sx if sx else 0.0, y / sy if sy else 0.0
            for wave in range(1, waves + 1):
                sign = -1. if system.has_pose and lens.field_type == "ANGLE" else 1.
                base = math.atan2(sign * y, sign * x) if x or y else np.pi / 2
                for count in counts:
                    previous = best.copy()
                    indices = np.arange(count) if count == counts[0] else np.arange(1, count, 2)
                    angles = base + indices * (2 * np.pi / count)
                    _widen_to_rim(best, trace, wave, hx, hy, np.cos(angles), np.sin(angles))
                    if count >= (2 if fast else 32) and np.all(best[physical] <= previous[physical] * 1.0001):
                        break
    out = {}
    for it, radius in zip(system.items, best):
        if it.type == "COORDBRK":
            out[it.index] = 0.0
        elif it.surface.semi_fixed:
            out[it.index] = it.semi
        elif not it.is_stop and not it.is_image:
            out[it.index] = float(radius) * (1.0 + 0.01 * abs(percent)) + abs(margin)
        else:
            out[it.index] = float(radius)
    return out
