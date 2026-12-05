import json
from pathlib import Path

import numpy as np
import pytest

from rtc.pop import IncoherentPlane, PopSettings, propagate, read_beam
from rtc.pop.operands import pop_data, pop_pixel
from saos.backend.rtc import RtcBackend


ROOT = Path(__file__).parents[1] / "fixtures"
NATIVE = ROOT / "rtc/pop/unpolarized"
SETTINGS = PopSettings(wave=2, waist=(.5, .5), width=(4., 4.), input_power=1.,
                       polarization=True, separate_xy=True, receiver_waists=(.25, .25))


@pytest.fixture(scope="module")
def planes():
    return propagate(ROOT / "cases/sequential.zmx", SETTINGS)


@pytest.mark.parametrize("record", json.loads((NATIVE / "truth.json").read_text(encoding="utf-8"))["surfaces"])
def test_unpolarized_jones_states_and_pixel_statistics(planes, record):
    beam = planes[record["surface"]-1]
    assert isinstance(beam, IncoherentPlane)
    assert beam.surface == record["surface"]
    for key, state in zip(("aggregate", "plus", "minus"), (beam, *beam.states), strict=True):
        native, _ = read_beam(NATIVE / record["fields"][key], input_power=1.)
        for output, expected in ((state.field.ex, native.field.ex), (state.field.ey, native.field.ey)):
            assert np.linalg.norm(output-expected) < 1e-6*np.linalg.norm(expected)
            np.testing.assert_allclose(output, expected, rtol=0., atol=1e-6*abs(expected).max())
    for code, pixel, value in record["POPI"]:
        assert pop_pixel(beam, code, pixel) == pytest.approx(value, rel=1e-6, abs=1e-10)
    for code, extra, value in record["POPD"]:
        assert pop_data(beam, code, extra, receiver_waists=(.25, .25)) == pytest.approx(value, rel=1e-6, abs=2e-9)
    backend = RtcBackend(ROOT / "cases/sequential.zmx", standalone=True, pop_settings=SETTINGS)
    for column, expected in enumerate(record["FICP"]):
        assert backend.operand("FICP", beam.surface, 2, [column, 1]) == pytest.approx(expected, rel=1e-8, abs=1e-10)
