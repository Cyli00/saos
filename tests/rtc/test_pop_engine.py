from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc.pop import PopSettings, propagate, read_beam

ROOT = Path(__file__).parents[1] / "fixtures"
POP = ROOT / "rtc/pop"
SOURCE = PopSettings(wave=2, waist=(.5, .5), width=(4., 4.), input_power=1.)


@pytest.mark.parametrize("name", ["space", "sequential"])
def test_prescription_to_all_surfaces(name):
    lens = ROOT / "cases/sequential.zmx" if name == "sequential" else POP / name / "space.zmx"
    planes = propagate(lens, SOURCE)
    assert [p.surface for p in planes] == [1, 2, 3, 4]
    for expected_surface, actual in enumerate(planes, start=1):
        expected, _ = read_beam(POP / name / f"s{expected_surface}.zbf", input_power=1.)
        assert (actual.field.dx, actual.field.dy) == pytest.approx((expected.field.dx, expected.field.dy), rel=1e-8)
        for pilot, reference in zip((actual.pilot_x, actual.pilot_y), (expected.pilot_x, expected.pilot_y)):
            assert vars(pilot) == pytest.approx(vars(reference), rel=1e-8, abs=2e-9)
        assert np.linalg.norm(actual.field.ex-expected.field.ex) < 1e-6*np.linalg.norm(expected.field.ex)
        np.testing.assert_allclose(actual.field.ex, expected.field.ex, rtol=0.,
                                   atol=1e-6*np.max(abs(expected.field.ex)))


def test_explicit_surface_range_and_prescription_limits():
    assert [p.surface for p in propagate(POP / "space/space.zmx", replace(SOURCE, start=2, end=3))] == [2, 3]
    with pytest.raises(NotImplementedError):
        propagate(ROOT / "cases/folded.zmx", SOURCE)
