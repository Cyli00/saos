from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc.pop import PopSettings, propagate, read_beam

ROOT = Path(__file__).parents[1] / "fixtures"
POP = ROOT / "rtc/pop"
SOURCE = PopSettings(wave=2, waist=(.5, .5), width=(4., 4.), input_power=1.)


@pytest.mark.parametrize("name", ["space", "sequential", "focusing", "singlet"])
def test_prescription_to_all_surfaces(name):
    lens = ROOT / "cases/sequential.zmx" if name == "sequential" else POP / name / f"{name}.zmx"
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


@pytest.mark.parametrize("name", ["resample", "resample_phase", "resample_auto"])
def test_native_resample_controls(name):
    root = POP / "controls"
    actual = propagate(root / f"{name}.zmx", SOURCE, end=1)[0].field
    expected = read_beam(root / f"{name}-1.zbf", input_power=1.)[0].field
    assert actual.ex.shape == expected.ex.shape
    assert (actual.dx, actual.dy) == pytest.approx((expected.dx, expected.dy), rel=1e-12)
    assert np.linalg.norm(actual.ex-expected.ex) < 1e-8*np.linalg.norm(expected.ex)


def test_surface_clear_aperture():
    from rtc import zmx
    from rtc.system import OpticalSystem

    lens = zmx.parse(POP / "space/space.zmx")
    lens.surface(1).aperture_code = 1
    lens.surface(1).ap_max = .43
    actual = propagate(OpticalSystem(lens, .5876), SOURCE, end=1)[0].field
    expected = read_beam(POP / "controls/aperture-1.zbf", input_power=1.)[0].field
    np.testing.assert_allclose(actual.ex, expected.ex, rtol=1e-12, atol=1e-15)


@pytest.mark.parametrize("case", ["sequential", "singlet"])
def test_prescription_to_polarized_complex_fields(case):
    lens = ROOT / "cases/sequential.zmx" if case == "sequential" else POP / "singlet/singlet.zmx"
    settings = replace(SOURCE, polarization=True, separate_xy=True, jones=(.8, .6*np.exp(1j*np.deg2rad(37.))))
    for actual in propagate(lens, settings):
        native = POP / f"{case}_jones" / f"s{actual.surface}.zbf"
        expected = read_beam(native, input_power=1.)[0].field
        for component, truth in zip((actual.field.ex, actual.field.ey), (expected.ex, expected.ey)):
            assert np.linalg.norm(component-truth) <= 1e-6*np.linalg.norm(truth)
            assert np.max(abs(component-truth)) <= 1e-6*np.max(abs(truth))


def test_uses_prescribed_incident_polarization():
    from rtc import zmx
    from rtc.system import OpticalSystem

    lens = zmx.parse(ROOT / "cases/sequential.zmx")
    lens.polarization = replace(lens.polarization, unpolarized=False, jx=.8, jy=.6, x_phase=0., y_phase=37.)
    actual = propagate(OpticalSystem(lens, .5876), replace(SOURCE, polarization=True, separate_xy=True))[-1].field
    expected = read_beam(POP / "sequential_jones/s4.zbf", input_power=1.)[0].field
    for component, reference in zip((actual.ex, actual.ey), (expected.ex, expected.ey)):
        assert np.linalg.norm(component-reference) < 1e-6*np.linalg.norm(reference)


def test_pop_launches_the_power_and_jones_field_from_zbf():
    settings = PopSettings(source="File", beam_file=POP / "polarized/s4.zbf", wave=2, end=1)
    actual = propagate(POP / "space/space.zmx", settings)[0].field
    native = read_beam(POP / "sources/file_control.zbf", input_power=1.)[0].field
    assert actual.input_power == pytest.approx(np.sum(abs(native.ex)**2+abs(native.ey)**2)*native.dx*native.dy,
                                               rel=1e-12)
    for component, reference in zip((actual.ex, actual.ey), (native.ex, native.ey)):
        assert np.linalg.norm(component-reference) < 1e-12*np.linalg.norm(reference)


@pytest.mark.parametrize("case", ["singlet", "focusing"])
def test_focused_receiver_efficiencies_from_prescription(case):
    import json
    from rtc.pop.operands import pop_data

    truth = json.loads((POP / case / "truth.json").read_bytes())
    expected = {code: value for code, _, value in truth["surfaces"][-1]["POPD"]}
    beam = propagate(POP / case / f"{case}.zmx", SOURCE)[-1]
    for code in (0, 1, 2, 3, 4):
        actual = pop_data(beam, code, receiver_waists=truth["receiver_waists"])
        assert actual == pytest.approx(expected[code], rel=1e-6, abs=0.)
