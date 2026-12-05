from pathlib import Path

import numpy as np
import pytest

from rtc.pop import PopSettings, propagate, read_beam


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TRUTH = FIXTURES / "rtc" / "pop"


@pytest.mark.parametrize("settings,directory,prefix", [
    (PopSettings(), "controls", "default-"),
    (PopSettings(waist=(.5, .5), width=(4., 4.), input_power=1.), "singlet", "s"),
])
def test_transmitted_power_and_relative_phase(settings, directory, prefix):
    path = (FIXTURES / "cases" / "sequential.zmx" if directory == "controls"
            else TRUTH / directory / "singlet.zmx")
    for plane in propagate(path, settings):
        field = plane.field
        saved, _ = read_beam(TRUTH / directory / f"{prefix}{plane.surface}.zbf", input_power=field.input_power)
        native = saved.field
        power = field.dx*field.dy*np.vdot(field.ex, field.ex).real
        expected = native.dx*native.dy*np.vdot(native.ex, native.ex).real
        assert power == pytest.approx(expected, rel=1e-12)
        piston = np.angle(np.vdot(native.ex, field.ex))
        assert np.linalg.norm(field.ex*np.exp(-1j*piston)-native.ex)/np.linalg.norm(native.ex) < 1e-8
