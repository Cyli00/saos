"""六个标准镜头的 POP 适用性与已保存终面场的 FICP 真值。"""

import json
from pathlib import Path

import pytest

from rtc.analysis.fiber import fiber_coupling
from rtc.analysis.pop_fiber import gaussian_receiver, pop_fiber_overlap, read_zbf
from rtc.registry import OPERANDS

FIXTURES = Path(__file__).parents[1] / "fixtures"
TRUTH = FIXTURES / "rtc" / "beams2" / "pop" / "cases"


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective", "reflective_wide", "folded", "mixed"])
def test_pop_coupling_from_standard_case_exit_beam(name):
    data = json.loads((TRUTH / f"{name}.json").read_text(encoding="utf-8"))
    beam = read_zbf(TRUTH / data["zbf"], input_power=data["input_power"])
    receiver = gaussian_receiver(beam, *data["receiver_waists"])
    result = pop_fiber_overlap(beam, receiver)
    assert [result.coupling, result.system_efficiency, result.receiver_efficiency] == pytest.approx(
        data["POPD"][:3], rel=1e-9, abs=0.)

    class Source:
        def pop_fiber_inputs(self, surface, wave, field):
            if (surface, wave, field) != (0, data["wave"], data["field"]):
                raise ValueError("requested field differs from the saved POP field")
            return beam, receiver

    actual = [OPERANDS.evaluate("FICP", Source(), 0, data["wave"], [i, 1]) for i in range(7)]
    assert actual == pytest.approx(data["FICP"], rel=1e-9, abs=0.)


def test_pure_nsc_has_no_sequential_fiber_analysis():
    data = json.loads((TRUTH / "non_sequential.json").read_text(encoding="utf-8"))
    assert not data["available"]
    with pytest.raises(NotImplementedError):
        fiber_coupling(FIXTURES / "cases" / "non_sequential.zmx")
