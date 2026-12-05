import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.system import OpticalSystem
from rtc.tolerance.roll import roll
from rtc.tolerance.rows import Row
from rtc.trace import trace


DATA = Path(__file__).resolve().parents[1] / "fixtures/rtc/toler/perturb/sequential.json"


@pytest.fixture(scope="module")
def recorded():
    return json.loads(DATA.read_text())


@pytest.mark.parametrize("name", ["TRLX", "TRLY", "TRLR", "TRLX_last"])
@pytest.mark.parametrize("endpoint", ["min", "max"])
def test_spherical_roll_saved_lens_and_image_rays(recorded, name, endpoint):
    case = recorded["operands"][name]
    first, last, pivot = case["params"]
    low, high = case["limits"]
    original = zmx.parse_text(recorded["zmx"])
    rolled = roll(original, Row(case["operand"], first, last, low, high, pivot), low if endpoint == "min" else high)
    saved = zmx.parse_text(case[endpoint]["zmx"])
    assert len(rolled.surfaces) == len(saved.surfaces)
    for actual, expected in zip(rolled.surfaces, saved.surfaces, strict=True):
        assert actual.type == expected.type
        assert actual.curvature == pytest.approx(expected.curvature, abs=1e-15)
        assert actual.thickness == pytest.approx(expected.thickness, abs=1e-10)
        if actual.type == "COORDBRK":
            np.testing.assert_allclose(list(actual.params.values()), list(expected.params.values()), rtol=0, atol=1e-12)
    for wave, hx, hy, px, py, error, vignette, *image_ray in case[endpoint]["rays"]:
        result = trace(OpticalSystem(rolled, rolled.active_wavelengths[int(wave)-1][0]), [px], [py], hx, hy)
        assert (result.error[0], result.vig[0]) == (error, vignette)
        np.testing.assert_allclose([getattr(result, k)[0, -1] for k in ("x", "y", "z", "l", "m", "n")],
                                   image_ray, rtol=0, atol=1e-9)


def test_roll_rejects_invalid_pivot_and_unreachable_tir(recorded):
    lens = zmx.parse_text(recorded["zmx"])
    with pytest.raises(ValueError, match="pivot"):
        roll(lens, Row("TRLX", 1, 3, int3=2), .01)
    with pytest.raises(ValueError, match="runout"):
        roll(lens, Row("TRLY", 1, 3, int3=1), 1000.)
