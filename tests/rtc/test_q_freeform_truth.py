"""逐项回放 Q 自由曲面的面形、实际法向与近轴光焦度。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import firstorder, geometry, zmx
from rtc.system import OpticalSystem

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces"


@pytest.mark.parametrize("name", ["QFREEFORM_probe", "QFREEFORM_probe3"])
def test_each_freeform_mode_against_opticstudio(name):
    record = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    for parameter, value, focal_length, *samples in record["modes"]:
        lens = zmx.parse_text(record["zmx"])
        surface = lens.surface(1)
        surface.params[parameter] = value
        grid = np.reshape(samples, (-1, 5))
        got = np.column_stack(geometry.make(surface).sag(*grid[:, :2].T))
        np.testing.assert_allclose(got, grid[:, 2:], atol=1e-12, rtol=0)
        assert firstorder.effl(OpticalSystem(lens)) == pytest.approx(focal_length, rel=1e-9)


def test_unreconciled_freeform_power_is_refused():
    record = json.loads((FIXTURES / "QFREEFORM_high.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(record["zmx"])
    surface = lens.surface(1)
    surface.params[3] = 21
    with pytest.raises(ValueError, match="maximum term"):
        geometry.make(surface).sag(1.3, -2.4)
    with pytest.raises(ValueError, match="maximum term"):
        firstorder.effl(OpticalSystem(lens))
