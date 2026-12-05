from pathlib import Path

import numpy as np
import pytest

from rtc.pop.propagators import propagate_axis
from rtc.pop.zbf import read_beam, write_zbf


ROOT = Path(__file__).parents[1] / "fixtures/rtc/pop"


@pytest.mark.parametrize(("case", "start", "distance"), [
    ("space", 1, 2.), ("space", 2, 100.), ("space", 3, 2000.),
    ("focusing", 2, 25.), ("focusing", 3, 25.), ("sequential", 3, 97.506742),
])
def test_free_space_complex_field(case, start, distance):
    initial, _ = read_beam(ROOT / case / f"s{start}.zbf", surface=start, input_power=1.)
    final, _ = read_beam(ROOT / case / f"s{start+1}.zbf", surface=start+1, input_power=1.)
    f = initial.field
    ex, dx = propagate_axis(f.ex, 1, f.dx, f.wavelength_mm, initial.pilot_x, distance)
    ex, dy = propagate_axis(ex, 0, f.dy, f.wavelength_mm, initial.pilot_y, distance)
    assert (dx, dy) == pytest.approx((final.field.dx, final.field.dy), rel=1e-6)
    assert np.linalg.norm(ex - final.field.ex) < 1e-6 * np.linalg.norm(final.field.ex)


@pytest.mark.parametrize("case", ["polarized", "space"])
@pytest.mark.parametrize("units", ["mm", "cm", "in", "m"])
@pytest.mark.parametrize("text_format", [True, False])
def test_zbf_units_and_jones_components(tmp_path, case, units, text_format):
    source, efficiencies = read_beam(ROOT / case / "s3.zbf", surface=3, input_power=1.)
    path = tmp_path / "beam.zbf"
    write_zbf(path, source, units=units, text=text_format, receiver_efficiency=efficiencies[0], system_efficiency=efficiencies[1])
    actual, actual_eff = read_beam(path, surface=3, input_power=1.)
    assert actual_eff == efficiencies
    assert actual.index == source.index
    for direction in ("pilot_x", "pilot_y"):
        assert vars(getattr(actual, direction)) == pytest.approx(vars(getattr(source, direction)), rel=1e-14)
    for key in ("dx", "dy", "wavelength_mm", "reference_radii"):
        assert getattr(actual.field, key) == pytest.approx(getattr(source.field, key), rel=1e-14)
    for key in ("ex", "ey"):
        expected = getattr(source.field, key)
        if expected is None:
            assert getattr(actual.field, key) is None
        else:
            np.testing.assert_allclose(getattr(actual.field, key), expected, rtol=1e-14, atol=0.)


def test_pilot_phase_radius_and_sampling_reference():
    waist, _ = read_beam(ROOT / "space/s1.zbf", input_power=1.)
    assert waist.pilot_x.phase_radius == np.inf
    near, _ = read_beam(ROOT / "space/s2.zbf", input_power=1.)
    p = near.pilot_x
    assert 1/p.phase_radius == pytest.approx((1/complex(p.position, p.rayleigh)).real)
    assert p.reference_radius == np.inf
