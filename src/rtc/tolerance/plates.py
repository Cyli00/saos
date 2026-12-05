"""用供应商球面检验样板拟合可变半径，每固定一个半径就用当前 MFE 重优化剩余变量。"""

import math
import time
from dataclasses import dataclass
from pathlib import Path

from ..zmx import Lens, decode_zmx_bytes


@dataclass(frozen=True)
class Plate:
    part: str
    radius: float
    diameter: float
    shape: int

    def __post_init__(self):
        if not self.part or any(c.isspace() for c in self.part):
            raise ValueError("test plate needs a part number without whitespace")
        if not math.isfinite(self.radius) or not math.isfinite(self.diameter) or self.diameter < 0 or self.shape not in (-1, 0, 1):
            raise ValueError("invalid test plate radius, diameter or shape")


def read_plates(path):
    """读取标准四列 TPD 文件；半径和直径均为 mm，形状 −1/0/+1 分别为凹/两面/凸。"""
    plates = []
    for number, line in enumerate(decode_zmx_bytes(Path(path).read_bytes()).splitlines(), 1):
        text = line.partition("!")[0].strip()
        if not text:
            continue
        try:
            part, radius, diameter, shape = text.split()
            plates.append(Plate(part, float(radius), float(diameter), int(shape)))
        except ValueError as exc:
            raise ValueError(f"invalid test plate at line {number}") from exc
        if len(plates) > 30000:
            raise ValueError("test plate lists are limited to 30000 entries")
    return tuple(plates)


@dataclass(frozen=True)
class Match:
    variable: str
    old_radius: float
    radius: float
    parts: tuple
    edge_sag_difference: float
    merit_after_substitution: float
    merit_after_optimization: float


@dataclass(frozen=True)
class FitResult:
    lens: Lens
    method: str
    initial_merit: float
    optimized_start_merit: float
    merit: float
    matches: tuple
    unmatched: tuple


_METHODS = ("best_to_worst", "worst_to_best", "long_to_short", "short_to_long")


def _sag(radius, height):
    if radius == 0.:
        return 0.
    ratio = height / radius
    return height * ratio / (1 + math.sqrt(1 - ratio**2))


def _nearest(plates, radius, semi, shapes):
    if not math.isfinite(radius) or not 0 < semi <= abs(radius):
        return None
    sag = _sag(abs(radius), semi)
    candidates = {}
    for plate in plates:
        r = abs(plate.radius)
        if (r and r < semi) or (plate.diameter and plate.diameter < 1.5 * semi):
            continue
        if abs(sag - _sag(r, semi)) > .2:
            continue
        if plate.shape == 0:
            candidates.setdefault(r, {}).setdefault(0, plate.part)
        elif plate.shape in shapes:
            candidates.setdefault(r, {}).setdefault(plate.shape, plate.part)
    best = None
    for r, parts in candidates.items():
        if 0 in parts:
            ids = (parts[0],)
        elif all(shape in parts for shape in shapes):
            ids = tuple(parts[shape] for shape in shapes)
        else:
            continue
        diff = abs(sag - _sag(r, semi))
        if best is None or diff < best[0]:
            best = diff, math.copysign(r, radius), ids
    return best


def _radii(editor):
    for key in editor.variables():
        if key.startswith("config."):
            _, config, row = key.split(".")
            surface, column = editor.config_cell_target(key)
            if column == "curvature":
                yield key, surface, int(config), int(row)
        elif key.endswith(".curvature"):
            yield key, int(key.split(".")[0]), editor.lens.current_config, None


def _shapes(view, index, radius):
    direction = -1 if sum(s.mirror for s in view.surfaces[:index]) % 2 else 1
    sign = 1 if radius * direction > 0 else -1
    surface = view.surface(index)
    if surface.mirror:
        return (-sign,)
    # 反射面后面仍是入射侧的介质：往前找最后一个折射面的材料
    previous = next((s for s in reversed(view.surfaces[:index]) if s.type != "COORDBRK" and not s.mirror), view.surfaces[0])
    if previous.material is not None and surface.material is not None:
        return (-1, 1)
    return (sign,) if previous.material is not None else (-sign,)


def fit_plates(lens, plates, *, method="all", cycles="auto", max_seconds=120., should_cancel=None):
    """按可变 LDE 半径及 CRVT 结构单元拟合。返回独立处方、选择顺序、误差和未匹配变量。

    限定 mm 处方；按顶点半径的球面边缘弧矢差排序。all 依次尝试四种顺序，比较最终 MFE。
    cycles 取 rtc 本地优化器支持的 auto、1、5、10、50，max_seconds 为整个拟合的时限。
    """
    from saos.backend.rtc import CYCLES, RtcBackend

    plates = tuple(plates)
    if not 0 < len(plates) <= 30000 or not all(isinstance(p, Plate) for p in plates):
        raise ValueError("provide between 1 and 30000 test plates")
    if lens.units.upper() != "MM":
        raise NotImplementedError("test plate fitting requires a millimetre prescription")
    if method not in ("all", *_METHODS) or str(cycles) not in CYCLES:
        raise ValueError("unknown fitting method or optimization cycle count")
    if not math.isfinite(max_seconds) or max_seconds <= 0:
        raise ValueError("max_seconds must be positive and finite")
    deadline = time.monotonic() + max_seconds

    def remaining():
        if should_cancel and should_cancel():
            raise InterruptedError("test plate fitting cancelled")
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("test plate fitting timed out")
        return left

    def optimize(editor):
        if editor.variables():
            editor.optimize(str(cycles), max_seconds=remaining(), should_cancel=should_cancel)
        remaining()
        return editor.merit_value()

    remaining()
    start = RtcBackend.from_lens(lens)
    initial = start.merit_value()
    optimized = optimize(start) if any(_radii(start)) else initial

    def run(order):
        editor = RtcBackend.from_lens(start.lens)
        matches, unmatched = [], []
        while True:
            remaining()
            choices = []
            for key, index, config, row in _radii(editor):
                remaining()
                if key in unmatched:
                    continue
                curvature = editor.get_param(key)
                radius = 1 / curvature if curvature else math.inf
                view = editor.lens.configured(config)
                semi = view.surface(index).semi_diameter
                spec = _nearest(plates, radius, semi, _shapes(view, index, radius))
                if spec is None:
                    unmatched.append(key)
                    continue
                diff, fitted, parts = spec
                priority = {"best_to_worst": diff, "worst_to_best": -diff,
                            "long_to_short": -abs(radius), "short_to_long": abs(radius)}[order]
                choices.append((priority, key, index, config, row, radius, fitted, parts, diff))
            if not choices:
                break
            _, key, index, config, row, radius, fitted, parts, diff = min(choices, key=lambda c: c[0])
            editor.set_param(key, 1 / fitted if fitted else 0.)
            if row is None or config == editor.config:
                editor.vary(index, "curvature", False)
            else:
                editor.vary_config([row], [config], False)
            merit = editor.merit_value()
            matches.append(Match(key, radius, fitted, parts, diff, merit, optimize(editor)))
        return FitResult(editor.lens, order, initial, optimized, editor.merit_value(), tuple(matches), tuple(unmatched))

    return min((run(order) for order in (_METHODS if method == "all" else (method,))), key=lambda r: r.merit)
