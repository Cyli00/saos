"""Universal Plot 的一维和二维等间距采样，每个取样点使用独立镜头。"""

import copy
from dataclasses import dataclass
import math

import numpy as np

from ..registry import OPERANDS
from ..system import OpticalSystem
from .. import coating_operands, lens_data, solves


SURFACE_OPS = {"thickness": "THIC", "radius": "CRVT", "curvature": "CRVT", "conic": "CONN", "parameter": "PRAM"}


@dataclass(frozen=True)
class Axis:
    """扫描量及含首尾的网格。面号沿用 LDE；视场、波长、面参数和结构操作数行从 1 起。"""

    kind: str
    start: float
    stop: float
    steps: int
    surface: int = 0
    number: int = 1

    def coordinates(self):
        if isinstance(self.steps, bool) or not isinstance(self.steps, int) or not 2 <= self.steps <= 10000:
            raise ValueError("steps must be an integer in 2..10000")
        if not np.isfinite([self.start, self.stop]).all():
            raise ValueError("scan endpoints must be finite")
        if any(isinstance(i, bool) or not isinstance(i, int) for i in (self.surface, self.number)):
            raise ValueError("surface and variable numbers must be integers")
        return np.linspace(self.start, self.stop, self.steps)

    def target(self, lens):
        if self.kind in SURFACE_OPS:
            par = self.number if self.kind == "parameter" else 0
            return SURFACE_OPS[self.kind], self.surface, par, lens.current_config
        if self.kind == "configuration_value":
            keys = lens.row_keys()
            if not 1 <= self.number <= len(keys) or not 1 <= self.surface <= lens.num_configs:
                raise ValueError("configuration row or number out of range")
            if keys[self.number - 1][0] in ("TEMP", "PRES"):
                return self.kind, self.number, self.surface
            return *keys[self.number - 1], self.surface
        return self.kind, self.number

    def apply(self, lens, value):
        if self.kind in SURFACE_OPS:
            surface = lens.surface(self.surface)
            attr = {"radius": "curvature", "parameter": f"par{self.number}"}.get(self.kind, self.kind)
            col = "radius" if attr == "curvature" else attr
            if col in surface.solves:
                raise NotImplementedError("independent variable is controlled by an LDE solve")
            if self.kind == "parameter":
                if self.number < 1:
                    raise ValueError("parameter index must be positive")
                solves.apply(surface, col, value)
            else:
                setattr(surface, attr, (1. / value if value else 0.) if self.kind == "radius" else value)
            op = SURFACE_OPS[self.kind]
            cell = lens.cell(op, self.surface, lens.current_config, self.number if op == "PRAM" else 0)
            if cell is not None:
                if cell.solve_code not in (0, 1):
                    raise ValueError("surface parameter controlled by a configuration solve")
                cell.value, cell.edited = (surface.curvature if op == "CRVT" else value), True
        elif self.kind in ("field_x", "field_y"):
            if not 1 <= self.number <= len(lens.fields):
                raise ValueError("field out of range")
            x, y, weight = lens.fields[self.number - 1]
            lens.fields[self.number - 1] = (value, y, weight) if self.kind == "field_x" else (x, value, weight)
        elif self.kind == "wavelength":
            if not 1 <= self.number <= len(lens.active_wavelengths) or value <= 0:
                raise ValueError("invalid wavelength or wavelength number")
            lens.wavelengths[self.number - 1] = value, lens.wavelengths[self.number - 1][1]
        elif self.kind == "configuration":
            if not value.is_integer() or not 1 <= value <= lens.num_configs:
                raise ValueError("configuration numbers must be integers in the lens range")
            lens.current_config = int(value)
        elif self.kind == "configuration_value":
            self.target(lens)
            cell = lens.operand_cells(self.surface)[self.number - 1]
            if cell.solve_code not in (0, 1) or cell.op in ("GLSS", "MOFF"):
                raise ValueError("configuration cell is not an independent numeric value")
            cell.value, cell.edited = value, True
        else:
            raise ValueError(f"unknown universal plot variable {self.kind}")


class LensSource:
    """为一个已求解的镜头提供注册操作数使用的各波长系统。"""

    def __init__(self, lens):
        self.lens = lens
        self.view = lens.configured(lens.current_config)
        self.systems = {}

    def lens_view(self):
        return self.view

    def system(self, wave):
        if wave not in self.systems:
            self.systems[wave] = OpticalSystem(self.lens, self.view.active_wavelengths[wave - 1][0])
        return self.systems[wave]

    def thickness_span(self, first, last):
        if not 1 <= first <= last < len(self.lens.surfaces):
            raise ValueError("surface range out of bounds")
        lengths = [sum(self.lens.thickness(i, c) for i in range(first, last + 1)) for c in range(1, self.lens.num_configs + 1)]
        return max(lengths) - min(lengths)


@dataclass(frozen=True)
class UniversalPlot:
    x: np.ndarray
    y: np.ndarray | None
    values: np.ndarray


def _merit(lens, source):
    numerator = denominator = 0.
    for row in lens.mfe:
        if row.op in ("BLNK", "DMFS"):
            continue
        n = (row.numbers + [0.] * 10)[:10]
        if row.op == "CONF":
            if not n[0].is_integer() or not 1 <= n[0] <= lens.num_configs:
                raise ValueError("invalid CONF row")
            if int(n[0]) != lens.current_config:
                from ..tools import update_editor

                lens = copy.deepcopy(lens)
                lens.current_config = int(n[0])
                update_editor(lens)
                source = LensSource(lens)
            continue
        if row.op not in OPERANDS.table():
            raise NotImplementedError(f"provide the rtc merit evaluator for row {row.op}")
        if n[7] > 0:
            a, b, data = int(n[0]), int(n[1]), [*n[2:6], *n[8:10]]
            direction = lens_data.BOUNDARIES.get(row.op) or coating_operands.BOUNDARIES.get(row.op)
            if direction:
                if row.op == "ZTHI":
                    values = [(0, source.thickness_span(a, b))]
                elif row.op in lens_data.MECHANICAL_LIMITS:
                    values = lens_data.mechanical_components(source.lens_view(), row.op, a, b)
                elif row.op in coating_operands.BOUNDARIES:
                    values = coating_operands.components(source.lens_view(), row.op, a, b)
                else:
                    values = lens_data.components(source.system(lens.primary_wave), row.op, a, b, data)
                clip = min if direction == ">" else max
                v = n[6] + sum(clip(0., actual - n[6]) for _, actual in values)
            else:
                v = OPERANDS.evaluate(row.op, source, a, b, data)
            numerator += n[7] * (v - n[6]) ** 2
            denominator += n[7]
    return math.sqrt(numerator / denominator) if denominator else 0.


def universal_plot(lens, operand, x, y=None, *, int1=0, int2=0, data=(), merit=None):
    """含两轴端点，二维按原生文本的 [y,x] 排列，首行是 y.stop。

    MERIT 默认计算已登记的独立评价行及边界；含跨行状态、算术等指令时，传入接受
    取样镜头并返回总值的 rtc 评价函数求值器。未知操作数或无法计算的光学状态抛出异常。
    """
    from ..tools import update_editor

    name = operand.upper()
    if name != "MERIT" and name not in OPERANDS.table():
        raise NotImplementedError(f"unregistered rtc operand {name}")
    xs, ys = x.coordinates(), y.coordinates()[::-1] if y is not None else None
    if y is not None and x.target(lens) == y.target(lens):
        raise ValueError("the two independent variables must differ")
    if xs.size * (ys.size if ys is not None else 1) > 100000:
        raise ValueError("scan exceeds 100000 samples")
    values = np.empty((ys.size if ys is not None else 1, xs.size))
    for j, vy in enumerate(ys if ys is not None else (None,)):
        for i, vx in enumerate(xs):
            sample = copy.deepcopy(lens)
            x.apply(sample, float(vx))
            if y is not None:
                y.apply(sample, float(vy))
            update_editor(sample)
            if name == "MERIT" and merit is not None:
                values[j, i] = merit(sample)
            else:
                source = LensSource(sample)
                values[j, i] = _merit(sample, source) if name == "MERIT" else OPERANDS.evaluate(name, source, int1, int2, data)
    return UniversalPlot(xs, ys, values if ys is not None else values[0])
