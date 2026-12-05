"""扰动处方、调整补偿器并计算评价函数和 RSS。"""

import copy
from dataclasses import dataclass, replace
import math
from pathlib import Path

import numpy as np

from ..seidel import paraxial
from ..system import OpticalSystem
from .criteria import Criterion
from .groups import layout
from .irregularity import IRREGULAR
from .perturb import GROUP, perturb_many
from .roll import roll_layout


def plan(lens, rows=None):
    """按编辑器顺序解析测试波长、分布及补偿器。保留原始行号。"""
    entries, controls = [], []
    wave = lens.active_wavelengths[lens.primary_wave-1][0]
    distribution = None
    for i, row in enumerate(lens.tolerances if rows is None else rows):
        if not row.ignored and row.op == "SAVE" and not 0 <= row.int1 <= 9999:
            raise ValueError("SAVE number must be 0 to 9999")
        if row.ignored or row.op in ("TOFF", "COMM", "SAVE", "SEED"):
            continue
        if row.op == "TWAV":
            wave = row.minimum
            if wave < 0:
                raise ValueError("negative tolerance wavelength")
        elif row.op == "STAT":
            if row.int1 not in (0, 1, 2):
                raise NotImplementedError("user-defined tolerance distribution")
            distribution = (("normal", "uniform", "parabolic")[row.int1], min(10, row.int2 or 2))
        elif row.op in ("COMP", "CPAR", "CMCO"):
            controls.append(row)
        else:
            if row.minimum > row.maximum:
                raise ValueError(f"reversed tolerance bounds on row {i+1}")
            entries.append((i, row, wave, distribution))
    return entries, controls


def focus_error(lens):
    """近轴边缘光线在像面所需的轴向焦移，镜头单位。"""
    system = OpticalSystem(lens)
    marginal, _ = paraxial(system)
    height, slope, _ = marginal[-1]
    if not slope:
        raise ValueError("no finite paraxial focus")
    return -height / slope


class _Compensators:
    def __init__(self, lens, controls, criterion, nominal_values):
        self.lens, self.controls, self.criterion = lens, controls, criterion
        self.lo = np.array([r.minimum for r in controls], dtype=float)
        self.hi = np.array([r.maximum for r in controls], dtype=float)
        self.bounded = ((self.hi != 0) | (self.lo != 0)) & (criterion.kind != "merit")
        if np.any(self.lo > self.hi):
            raise ValueError("reversed compensator bounds")
        offsets = nominal_values - np.array([_setting(lens, r) for r in controls])
        self.lo += offsets
        self.hi += offsets
        self.wave = lens.active_wavelengths[lens.primary_wave-1][0]

    def values(self):
        return np.zeros(len(self.controls))

    def apply(self, x):
        self.trial = perturb_many(self.lens, [(r, v, self.wave) for r, v in zip(self.controls, x)])

    def measure(self, x):
        from saos.backend.rtc_optim import Point

        self.apply(x)
        r = self.criterion.residuals(self.trial)
        slack = np.r_[x[self.bounded]-self.lo[self.bounded], self.hi[self.bounded]-x[self.bounded]]
        return Point(x.copy(), r, slack, np.ones_like(slack), float(np.linalg.norm(r)))

    def jacobian(self, point):
        eye = np.eye(len(point.x))
        columns = []
        for d in eye:
            step = 1e-6 * max(1., abs(float(d @ point.x)))
            columns.append((self.measure(point.x+step*d).r - self.measure(point.x-step*d).r)/(2*step))
        return np.column_stack(columns), np.vstack((eye[self.bounded], -eye[self.bounded]))


def _compensator_surfaces(lens, changes, controls):
    groups = dict.fromkeys((r.int1, r.int2) for r, *_ in changes if r.op in GROUP)
    _, positions, gaps = layout(len(lens.surfaces), groups)
    for r, *_ in changes:
        if r.op in ("TRLX", "TRLY", "TRLR"):
            positions, gaps = roll_layout(len(lens.surfaces), r)
    return [r if r.op == "CMCO" else replace(r, int1=(gaps if r.op == "COMP" and r.int2 == 0
                                                      else positions)[r.int1]) for r in controls]


def _release_compensators(lens, controls):
    for r in controls:
        if r.op == "CMCO":
            continue
        s = lens.surface(r.int1)
        if r.op == "COMP":
            if r.int2 not in (0, 1, 2):
                raise ValueError("invalid compensator code")
            column = ("thickness", "radius", "conic")[r.int2]
            if column == "thickness":
                s.solve_thickness = 0
        elif r.op == "CPAR":
            column = f"par{r.int2}"
        else:
            raise ValueError(f"invalid compensator {r.op}")
        s.solves.pop(column, None)


def _setting(lens, row):
    if row.op == "CMCO":
        op, surface, par = lens.row_keys()[row.int1-1]
        return lens.cell(op, surface, row.int2, par).value
    surface = lens.surface(row.int1)
    if row.op == "CPAR":
        return surface.params.get(row.int2, 0.)
    return (surface.thickness, surface.curvature, surface.conic)[row.int2]


def evaluate(lens, changes=(), *, criterion=None, compensation="paraxial", controls=(), reference=None, cycles=5,
             absolute_compensators=False, monte_carlo=False, optimized_nominal=None):
    """返回已补偿的评价值、各补偿器的偏移及新处方；原处方不变。"""
    criterion = criterion or Criterion()
    changes = list(changes)
    base = lens
    if compensation == "optimize" and controls:
        if changes and optimized_nominal is None:
            _, _, optimized_nominal = evaluate(lens, criterion=criterion, compensation=compensation,
                                               controls=controls, cycles=cycles)
        base = copy.deepcopy(lens if optimized_nominal is None else optimized_nominal)
        _release_compensators(base, controls)
    trial = perturb_many(base, changes, monte_carlo=monte_carlo) if changes else copy.deepcopy(base)
    if compensation == "paraxial":
        nominal = focus_error(lens) if reference is None else reference
        delta = focus_error(trial) - nominal
        trial.surfaces[-2].thickness += delta
        shifts = (delta,)
    elif compensation == "optimize" and controls:
        from saos.backend.rtc_optim import local

        if not isinstance(cycles, int) or cycles < 1:
            raise ValueError("cycles must be a positive integer")
        shifted = _compensator_surfaces(lens, changes, controls)
        nominal_values = np.array([_setting(lens, r) for r in controls])
        problem = _Compensators(trial, shifted, criterion, nominal_values)
        local(problem, iterations=cycles)
        trial = problem.trial
        values = np.array([_setting(trial, r) for r in shifted])
        shifts = tuple(values if absolute_compensators else values - nominal_values)
    elif compensation in ("none", "optimize"):
        shifts = ()
    else:
        raise ValueError("unknown compensation mode")
    return criterion(trial), shifts, trial


def difference(value, nominal, change):
    delta = value - nominal
    if change == "linear":
        return delta
    if change == "rss":
        return math.copysign(math.sqrt(abs(delta*(value+nominal))), delta)
    raise ValueError("unknown criterion change mode")


@dataclass(frozen=True)
class Endpoint:
    tolerance: float
    value: float | None
    change: float | None
    compensators: tuple


@dataclass(frozen=True)
class SensitivityRow:
    index: int
    operand: object
    minimum: Endpoint
    maximum: Endpoint


@dataclass(frozen=True)
class CompensatorStatistics:
    minimum: float
    maximum: float
    mean: float
    population_sd: float


@dataclass(frozen=True)
class Sensitivity:
    nominal: float
    rows: tuple
    worst: tuple
    rss: float
    estimated: float

    @property
    def compensator_statistics(self):
        values = [endpoint.compensators for row in self.rows for endpoint in (row.minimum, row.maximum)
                  if endpoint.value is not None]
        return tuple(CompensatorStatistics(min(col), max(col), float(np.mean(col)), float(np.std(col)))
                     for col in zip(*values, strict=True))


def sensitivity(lens, rows=None, *, criterion=None, compensation="paraxial", change="linear", cycles=5, save=None):
    """逐项重置并计算两端。save 可传目录或 (编号, min/max, 镜头) 回调；缺省仅返回数值。"""
    criterion = criterion or Criterion()
    if isinstance(criterion, Criterion) and criterion.fields != "user" and criterion.kind not in ("merit", "boresight"):
        from ..tools import update_editor

        lens = criterion._source(lens).lens
        update_editor(lens)
        criterion = replace(criterion, fields="user")
    table = list(lens.tolerances if rows is None else rows)
    entries, controls = plan(lens, table)
    settings = dict(criterion=criterion, compensation=compensation, controls=controls, cycles=cycles, absolute_compensators=True)
    if compensation == "paraxial":
        settings["reference"] = focus_error(lens)
    nominal, _, settings["optimized_nominal"] = evaluate(lens, **settings)
    results = []
    for i, row, wave, _ in entries:
        ends = []
        for side, value in (("min",row.minimum), ("max",row.maximum)):
            v, shifts, trial = evaluate(lens, [(row, value, wave)], **settings)
            delta = difference(v, nominal, change)
            if side == "min" and row.op in IRREGULAR and lens.surface(row.int1).type == "IRREGULA":
                ends.append(Endpoint(value, None, None, ()))
            else:
                ends.append(Endpoint(value, v, delta, shifts))
            if i+1 < len(table) and table[i+1].op == "SAVE" and table[i+1].int1 and not table[i+1].ignored and save:
                number = table[i+1].int1
                if callable(save):
                    save(number, side, trial)
                else:
                    from saos.backend.rtc_lens import write

                    directory = Path(save)
                    directory.mkdir(parents=True, exist_ok=True)
                    write(trial, directory / f"TSAV_{side.upper()}_{number:04d}.ZMX")
        results.append(SensitivityRow(i, row, *ends))
    return summarize_sensitivity(nominal, results, higher_is_better=criterion.higher_is_better, change=change)


def summarize_sensitivity(nominal, rows, *, higher_is_better, change):
    """对两个端点的平方变化取平均，再按 RSS 合成。"""
    worst = [(r.index, side, e.change) for r in rows for side, e in (("min", r.minimum), ("max", r.maximum))
             if e.change is not None]
    worst.sort(key=lambda e: e[2], reverse=not higher_is_better)
    rss = math.sqrt(.5 * sum(v**2 for _, _, v in worst))
    sign = -1 if higher_is_better else 1
    estimated = nominal + sign*rss if change == "linear" else math.sqrt(max(0., nominal**2 + sign*rss**2))
    return Sensitivity(nominal, tuple(rows), tuple(worst), rss, estimated)
