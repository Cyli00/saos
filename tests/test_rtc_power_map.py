"""回放功率场图、瞳图在轴上瞳心的 18 个数据项。"""

import json
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.power import power_map_value
from rtc.system import OpticalSystem
from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective"])
def test_axial_power_map_operands(case):
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    truth = json.loads((FIXTURES / "rtc" / "rays" / f"{case}_power.json").read_text(encoding="utf-8"))
    for name, surface, wave, data, expected in truth["defaults"]:
        assert backend.operand(name, surface, wave, data) == pytest.approx(expected, rel=1e-9)
    for name, surface, wave, hx, hy, px, py, values in truth["operands"]:
        if any((hx, hy, px, py)):
            continue
        coordinates = [hx, hy] if name == "POWF" else [hx, hy, px, py]
        for selector, expected in enumerate(values):
            got = backend.operand(name, surface, wave, [*coordinates, selector])
            assert got == pytest.approx(expected, rel=1e-9, abs=1e-14), (name, surface, wave, selector)


@pytest.mark.parametrize("field_pupil", [(0., .7, 0., 0.), (0., 0., 0., .6)])
def test_power_map_unreconciled_samples(field_pupil):
    system = OpticalSystem(zmx.parse(FIXTURES / "cases" / "iris.zmx"))
    with pytest.raises(NotImplementedError, match="off-axis"):
        power_map_value(system, 1, *field_pupil)
