"""几何追迹计算自动半口径，供镜头工具和编辑器重算共用。"""

import math

import numpy as np

RIM_RAYS = 16
NON_ROTATIONAL_TYPES = ("BICONIC", "BICONICX", "BICONICZ", "TOROIDAL", "TILTSURF", "XPOLYNOM", "IRREGULA", "CONJUGAT",
                        "FZERNSAG", "SZERNSAG", "AZERNSAG", "PARAX_XY", "TOROGRAT", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "CHEBYSHV", "QFREEFORM", "OFFAXISCF", "BINARY_1", "DGRATING", "FZERNPHA",
                        "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2")


def auto_semi_diameters(system, lens, config: int, waves: int, trace, *, experimental: bool = False) -> dict[int, float]:
    """自动半口径：各视场、各波长沿光瞳边缘的光线在每面的最大径向高度（OpticStudio 自动半口径的口径定义，未与它对账）。
    trace(wave, hx, hy, px, py) → rtc RayBlock。
    Automatic semi-diameters: the largest radial height of the pupil-rim rays of every field and wavelength."""
    if experimental or system.has_pose:
        return _adaptive_semi_diameters(system, lens, waves, trace)
    sx, sy = system._field_scale()
    angles = np.linspace(0.0, 2.0 * np.pi, RIM_RAYS, endpoint=False)
    px, py = np.cos(angles), np.sin(angles)
    hx = np.repeat([x / sx if sx else 0.0 for x, _, _ in lens.fields], RIM_RAYS)
    hy = np.repeat([y / sy if sy else 0.0 for _, y, _ in lens.fields], RIM_RAYS)
    px, py = np.tile(px, len(lens.fields)), np.tile(py, len(lens.fields))
    best: dict[int, float] = {}
    for w in range(1, waves + 1):
        block = trace(w, hx, hy, px, py)
        ok = block.error == 0
        if not ok.any():
            continue
        radius = np.fmax.reduce(np.hypot(block.x[ok], block.y[ok]), axis=0)
        for index, r in zip(block.surface_index, radius.tolist()):
            if math.isfinite(r):
                best[index] = max(best.get(index, 0.0), r)
    return best


def _widen_to_rim(local, trace, wave: int, hx: float, hy: float, px, py) -> None:
    """用这些光瞳方向的光线加宽 local（各面径向高度）；追迹失败的光线缩小光瞳重试。"""
    for retry in range(20):
        scale = 1.0 - 0.05 * retry
        block = trace(wave, np.full(px.size, hx), np.full(px.size, hy), scale * px, scale * py)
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
        px, py = px[failed], py[failed]


def _adaptive_semi_diameters(system, lens, waves: int, trace) -> dict[int, float]:
    """按 SDMA 的采样与余量求半口径；非同轴镜头默认使用。
    倾斜或偏心时从视场子午方向开始，嵌套采样至 128 个方向，比较各视场和波长累计的最大局部径向高度。

    旋转对称系统只沿 ±视场方向取边缘光线（轴上视场取 ±y）：truth.json 的 34 个旋转对称变体逐面相差不超过 3.4e-10 mm，
    带渐晕因子时也成立。非旋转对称面型没有对上（reflective_biconic、reflective_toroidal 的面 5），
    暂用嵌套方位角采样，快速模式从 32 个方向开始检查相对增长 1e-4，最多累计 256 个方向。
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
    rotational = not system.has_pose and not any(s.type.upper() in NON_ROTATIONAL_TYPES for s in lens.surfaces)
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
    for x, y, _ in lens.fields:
        hx, hy = x / sx if sx else 0.0, y / sy if sy else 0.0
        for wave in range(1, waves + 1):
            local = np.zeros_like(best)
            if system.has_pose:
                local = best
                # 切向边缘先取物点一侧：角视场的光线朝向与物点方位相反。
                sign = -1. if lens.field_type == "ANGLE" else 1.
                base = math.atan2(sign * y, sign * x) if x or y else np.pi / 2
                for count in (1, 2, 4, 8, 16, 32, 64, 128):
                    previous = local.copy()
                    angles = np.array([base]) if count == 1 else base + np.arange(1, count, 2) * (2 * np.pi / count)
                    _widen_to_rim(local, trace, wave, hx, hy, np.cos(angles), np.sin(angles))
                    if fast and count >= 2 and np.all(local[physical] <= previous[physical] * 1.0001):
                        break
            elif rotational:
                length = math.hypot(hx, hy)
                ux, uy = (hx / length, hy / length) if length else (0.0, 1.0)
                _widen_to_rim(local, trace, wave, hx, hy, np.array([ux, -ux]), np.array([uy, -uy]))
            else:
                for count in (2, 4, 8, 16, 32, 64, 128, 256):
                    previous = local.copy()
                    angles = np.array([0.0, np.pi]) if count == 2 else np.arange(1, count, 2) * (2 * np.pi / count)
                    _widen_to_rim(local, trace, wave, hx, hy, np.cos(angles), np.sin(angles))
                    if fast and count >= 32 and np.all(local <= previous * 1.0001):
                        break
            best = np.maximum(best, local)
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
