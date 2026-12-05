from pathlib import Path
import json

import pytest

from rtc.tolerance.rows import Row
from rtc.tolerance.wizard import wizard
from rtc.tools import make_focal
from rtc.zmx import parse, parse_text


FIXTURES = Path(__file__).parents[1] / "fixtures"
ORACLE = FIXTURES / "rtc" / "toler" / "wizard"


@pytest.mark.parametrize("case", ("sequential", "iris", "folded", "reflective", "mixed", "non_sequential"))
def test_wizard_matches_native_editor(case):
    lens = parse(FIXTURES / "cases" / f"{case}.zmx")
    data = json.loads((ORACLE / f"{case}.json").read_text())
    for variant, native in data["runs"].items():
        actual = wizard(lens, {} if variant == "default" else native["settings"])
        _check_rows(actual, native, variant)


def test_wizard_options_against_saved_prescriptions():
    cases = json.loads((ORACLE / "variants.json").read_text())["runs"]
    for variant, native in cases.items():
        actual = wizard(parse_text(native["zmx_before"]), native["settings"])
        _check_rows(actual, native, variant)


def _check_rows(actual, native, variant):
    assert len(actual) == len(native["tol_lines"]), variant
    for row, line, editor in zip(actual, native["tol_lines"], native["rows"], strict=True):
        expected = Row.parse(line)
        assert (row.op, row.int1, row.int2, row.int3, row.options, row.comment) == (
            expected.op, expected.int1, expected.int2, expected.int3, expected.options, editor[7]), variant
        assert (row.minimum, row.maximum) == pytest.approx((expected.minimum, expected.maximum), rel=1e-12, abs=1e-15), variant


def test_focus_compensation_at_measured_efl_steps():
    lens = parse(FIXTURES / "cases" / "sequential.zmx")
    data = json.loads((ORACLE / "focus_limits.json").read_text())
    for target, efl, lo, hi, _ in data["values"]:
        if str(target) in data["threshold_lenses"]:
            if target in (2.5, 10., 500.):
                continue
            tested = parse_text(data["threshold_lenses"][str(target)])
        else:
            tested = make_focal(lens, target)
        row = wizard(tested)[0]
        assert (row.minimum, row.maximum) == pytest.approx((lo, hi), rel=1e-14), efl
