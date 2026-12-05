from pathlib import Path

import numpy as np
import pytest

from rtc.pop import PopSettings, propagate, read_beam


def test_recomputed_pilot_and_complex_field_after_auto_resampling():
    controls = Path(__file__).parents[1] / "fixtures/rtc/pop/controls"
    expected, _ = read_beam(controls / "resample_auto-1.zbf", input_power=1., surface=1)
    settings = PopSettings(wave=2, input_power=1., waist=(.5, .5), width=(4., 4.))
    actual, = propagate(controls / "resample_auto.zmx", settings, end=1)
    for attr in ("pilot_x", "pilot_y"):
        assert vars(getattr(actual, attr)) == pytest.approx(vars(getattr(expected, attr)), rel=1e-8)
    assert (actual.field.dx, actual.field.dy) == pytest.approx((expected.field.dx, expected.field.dy), rel=1e-8)
    assert np.linalg.norm(actual.field.ex-expected.field.ex) < 1e-6*np.linalg.norm(expected.field.ex)
