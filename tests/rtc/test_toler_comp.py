import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.tolerance.criteria import Criterion
from rtc.tolerance.engine import evaluate, plan, sensitivity


FIXTURE = Path(__file__).parents[1] / "fixtures" / "rtc" / "toler" / "reports" / "compensators.json"


def _saved_setting(lens, control):
    if control.op == "CPAR":
        return next(s for s in lens.surfaces if s.type == "EVENASPH").params[control.int2]
    if control.op == "CMCO":
        op, index, par = lens.row_keys()[control.int1 - 1]
        return lens.cell(op, index, control.int2, par).value
    return lens.surfaces[-2].thickness


@pytest.mark.parametrize("name", ["asphere", "mce1", "mce2", "nested"])
def test_optimized_absolute_settings_against_saved_opticstudio_lenses(name):
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))["runs"][name]
    lens = zmx.parse_text(case["zmx"])
    entries, controls = plan(lens)
    control, = controls
    kwargs = dict(compensation="optimize", controls=controls, absolute_compensators=True)
    data = case["sensitivity"]
    nominal = data["criteria"][0]["nominal"]
    allowed_setting = {"CPAR": 1e-13, "CMCO": 2e-6, "COMP": 5e-8}[control.op]
    native_nominal = _saved_setting(zmx.parse_text(case["saved"][-1][0]), control)
    actual_nominal, settings, _ = evaluate(lens, **kwargs)
    assert settings == pytest.approx([native_nominal], rel=0., abs=allowed_setting)
    assert actual_nominal == pytest.approx(nominal, rel=1e-6)
    report = sensitivity(lens, compensation="optimize")
    assert report.nominal == pytest.approx(nominal, rel=1e-6)

    for (_, row, wave, _), comparison, pair, result in zip(entries, data["rows"], case["saved"], report.rows, strict=True):
        assert row.op == comparison["operand"]
        for endpoint, delta, raw, end in zip((row.minimum, row.maximum), comparison["effect"][0], pair,
                                              (result.minimum, result.maximum), strict=True):
            saved = zmx.parse_text(raw)
            expected = nominal + delta
            assert Criterion()(saved) == pytest.approx(expected, rel=1e-10)
            criterion, actual, _ = evaluate(lens, [(row, endpoint, wave)], **kwargs)
            assert actual == pytest.approx([_saved_setting(saved, control)], rel=0., abs=allowed_setting)
            assert criterion == pytest.approx(expected, rel=1e-6)
            assert end.value == pytest.approx(expected, rel=1e-6)
            assert end.compensators == pytest.approx([_saved_setting(saved, control)], rel=0., abs=allowed_setting)


def test_monte_carlo_compensator_on_last_surface_of_two_nested_groups():
    case = json.loads(FIXTURE.read_text(encoding="utf-8"))["runs"]["nested"]
    lens = zmx.parse_text(case["zmx"])
    entries, controls = plan(lens)
    mc = case["monte_carlo"]
    centers = np.array([dict(c["params"])["NominalValue"] for c in mc["columns"][2:]])
    for sample in mc["samples"]:
        deviations = np.asarray(sample[2:]) - centers
        changes = [(row, value, wave) for (_, row, wave, _), value in zip(entries, deviations, strict=True)]
        value, settings, trial = evaluate(lens, changes, compensation="optimize", controls=controls,
                                          absolute_compensators=True, monte_carlo=True)
        assert value == pytest.approx(sample[0], rel=1e-8)
        assert settings == pytest.approx([sample[1]], rel=0., abs=5e-8)
        assert trial.surfaces[-2].thickness == pytest.approx(sample[1], rel=0., abs=5e-8)
