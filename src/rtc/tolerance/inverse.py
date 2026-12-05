"""在每一行原有上下限内求公差预算，保留控制行及禁止反算的端点。"""

from dataclasses import dataclass, replace
import math

from scipy.optimize import brentq

from . import engine
from .criteria import Criterion


@dataclass(frozen=True)
class InverseSensitivity:
    """调整后的完整公差表，及在这些新端点上计算的灵敏度报告。"""

    rows: tuple
    report: engine.Sensitivity


def _limited_endpoint(lens, row, wave, bound, nominal, sign, budget, mode, change, settings):
    cache = {}

    def endpoint(fraction):
        if fraction not in cache:
            value, shifts, _ = engine.evaluate(lens, [(row, fraction*bound, wave)], **settings)
            delta = engine.difference(value, nominal, change)
            cache[fraction] = engine.Endpoint(fraction*bound, value, delta, shifts)
        return cache[fraction]

    def residual(fraction):
        evaluated = endpoint(fraction)
        degradation = evaluated.change if mode == "increment" else evaluated.value - nominal
        return sign * degradation - budget

    if not row.inverse_fixed and bound and residual(1.) > 0:
        fraction = brentq(residual, 0., 1., xtol=1e-11, maxiter=64)
    else:
        fraction = 1.
    return endpoint(fraction)


def inverse_sensitivity(lens, limit, *, mode="increment", rows=None, criterion=None, compensation="paraxial",
                        change="linear", cycles=5):
    """逆增量按有符号的劣化量收紧，逆限值按准则的绝对目标收紧。光学输入保持不变。

    高值较优的准则（MTF）按下降量计算预算。满足预算、或禁止反算的端点保留原值。
    每一端从零到起始公差之间求根，需要该段准则在目标附近连续、单调。
    """
    criterion = criterion or Criterion()
    if mode not in ("increment", "limit") or change not in ("linear", "rss") or not math.isfinite(limit):
        raise ValueError("invalid inverse sensitivity mode, change or limit")
    table = list(lens.tolerances if rows is None else rows)
    entries, controls = engine.plan(lens, table)
    settings = dict(criterion=criterion, compensation=compensation, controls=controls, cycles=cycles, absolute_compensators=True)
    if compensation == "paraxial":
        settings["reference"] = engine.focus_error(lens)
    nominal, _, settings["optimized_nominal"] = engine.evaluate(lens, **settings)
    sign = -1 if criterion.higher_is_better else 1
    budget = limit if mode == "increment" else sign * (limit - nominal)
    if budget <= 0:
        raise ValueError("inverse tolerance requires a positive permitted degradation")
    adjusted = []
    for index, row, wave, _ in entries:
        if row.op in engine.IRREGULAR and lens.surface(row.int1).type == "IRREGULA":
            raise ValueError("inverse tolerance requires two valid sensitivity endpoints")
        ends = []
        for bound in (row.minimum, row.maximum):
            ends.append(_limited_endpoint(lens, row, wave, bound, nominal, sign, budget, mode, change, settings))
        table[index] = replace(row, minimum=ends[0].tolerance, maximum=ends[1].tolerance)
        adjusted.append(engine.SensitivityRow(index, table[index], *ends))
    report = engine.summarize_sensitivity(nominal, adjusted, higher_is_better=criterion.higher_is_better, change=change)
    return InverseSensitivity(tuple(table), report)
