"""用 OpticStudio 的 OSCD 操作数逐波长核对正弦条件偏差。"""

import json
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.sine_condition import sine_condition
from rtc.system import OpticalSystem


FIXTURES = Path(__file__).parent / "fixtures"
RAYS = FIXTURES / "rtc" / "rays"


@pytest.mark.parametrize("case", (
    "sequential", "sequential_x", "sequential_weights", "iris", "iris_no_apertures",
    "iris_vignetting", "reflective", "reflective_no_obscuration",
))
def test_sine_condition_recorded_wavelengths(case):
    fixture = FIXTURES / "cases" / f"{case}.zmx"
    if fixture.exists():
        lens = zmx.parse(fixture)
    else:
        prescription = json.loads((RAYS / f"{case}.json").read_text(encoding="utf-8"))["zmx"]
        lens = zmx.parse_text(prescription)
    data = json.loads((RAYS / f"{case}_geometry.json").read_text(encoding="utf-8"))
    rows = [(wave, value) for op, _, wave, args, value in data["operands"] if op == "OSCD" and args == [0]]
    assert len(rows) == len(lens.active_wavelengths)
    for wave, expected in rows:
        system = OpticalSystem(lens, lens.active_wavelengths[wave - 1][0])
        assert sine_condition(system) == pytest.approx(expected, rel=1e-9, abs=1e-15)


def test_sine_condition_shack_zone():
    system = OpticalSystem(zmx.parse(FIXTURES / "cases" / "iris.zmx"))
    with pytest.raises(NotImplementedError, match="Shack"):
        sine_condition(system, 0.4)


def test_oscd_primary_wavelength_operand():
    from saos.backend.rtc import RtcBackend

    backend = RtcBackend(FIXTURES / "cases" / "iris.zmx", standalone=True)
    data = json.loads((RAYS / "iris_geometry.json").read_text(encoding="utf-8"))
    expected = next(row[-1] for row in data["operands"] if row[:4] == ["OSCD", 0, 2, [0]])
    assert backend.operand("OSCD", 0, 0, []) == pytest.approx(expected, rel=1e-9, abs=1e-15)
