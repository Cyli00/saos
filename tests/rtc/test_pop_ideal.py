from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.pop.engine import _space
from rtc.pop.surfaces import surface_transfer
from rtc.pop.zbf import read_beam
from rtc.system import OpticalSystem


ROOT = Path(__file__).parents[1] / "fixtures/rtc/pop/focusing"


def test_ideal_lens_absolute_complex_field():
    system = OpticalSystem(zmx.parse(ROOT / "focusing.zmx"), .5876)
    before = read_beam(ROOT / "s1.zbf", input_power=1., surface=1)[0]
    expected = read_beam(ROOT / "s2.zbf", input_power=1., surface=2)[0]
    result = surface_transfer(system, 1, _space(before, system.items[0].thickness))
    assert (result.field.dx, result.field.dy) == pytest.approx((expected.field.dx, expected.field.dy), rel=1e-12)
    assert np.linalg.norm(result.field.ex - expected.field.ex) <= 1e-6*np.linalg.norm(expected.field.ex)
    assert result.pilot_x.position == pytest.approx(expected.pilot_x.position, rel=1e-9)
