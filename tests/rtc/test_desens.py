from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.adtrace import Variable, trace_at
from rtc.system import OpticalSystem
from rtc.tolerance.perturb import perturb
from rtc.tolerance.rows import Row
from rtc.trace import trace


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize("wave", [0, 1, 2])
def test_catalog_tolerance_tangents_follow_the_displaced_image(wave):
    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    for surface in lens.surfaces:
        surface.solves.clear()
    wavelength = lens.active_wavelengths[wave][0]
    system = OpticalSystem(lens, wavelength)
    variables = [Variable(0, "nd_offset"), Variable(0, "vd_offset")]
    image = system.items[-1].index
    x, y = [.2, .3], [.7, -.4]
    actual = trace_at(system, x, y, variables, 0., .4).at(image)["y"]
    for j, (op, step) in enumerate((("TIND", 1e-5), ("TABB", .01))):
        def height(offset):
            trial = perturb(lens, Row(op, 1), offset)
            return trace(OpticalSystem(trial, wavelength), x, y, 0., .4).at(image)["y"]

        expected = (height(step) - height(-step)) / (2 * step)
        np.testing.assert_allclose(actual.d[j], expected, atol=1e-8, rtol=1e-6)
