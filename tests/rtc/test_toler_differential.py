import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.adtrace import Variable, system_with_variables
from rtc.analysis.wavefront import wavefront_rays
from rtc.system import OpticalSystem
from rtc.tolerance.differential import build_differential, row_differential, spot_differential
from rtc.trace import trace


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture(scope="module")
def axial():
    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    system = OpticalSystem(lens)
    variable = Variable(2, "thickness")
    axis = (np.arange(32) + .5) / 16 - 1
    x, y = np.meshgrid(axis, axis)
    disk = x**2 + y**2 < 1
    x, y = x[disk], y[disk]

    def residual(offset):
        trial = system_with_variables(system, [variable], [variable.value(system) + offset[0]])
        wave = wavefront_rays(trial, x, y, experimental=True)
        return (wave - wave.mean()) / np.sqrt(len(wave))

    return system, x, y, residual, build_differential(residual, [.001])


def test_wavefront_crosscheck_codev_tor(axial):
    system, x, _, _, model = axial
    data = json.loads((FIXTURES / "rtc/toler/differential/codev_sequential.json").read_text())
    tor = data["tor"]
    assert len(x) == tor["ray_count"]
    assert system.wavelength * 1000 == pytest.approx(data["wavelength_nm"])
    step = tor["thickness_mm"]
    assert model.nominal == pytest.approx(tor["nominal_rms"], abs=1e-8)
    np.testing.assert_allclose(model.sensitivity([-step], [step]),
                               [[tor["change_minus"], tor["change_plus"]]], rtol=0, atol=4e-6)
    np.testing.assert_allclose([model.quadratic[0, 0] * step**2, model.linear[0] * step, model.nominal**2],
                               [tor["a"], tor["b"], tor["c"]], rtol=6e-4, atol=0)


def test_focus_model_and_retraced_monte_carlo(axial):
    _, _, _, residual, model = axial
    draws = np.random.default_rng(5).uniform(-.004, .004, size=(64, 1))
    exact = np.array([np.linalg.norm(residual(offset)) for offset in draws])
    np.testing.assert_allclose(model.predict(draws), exact, rtol=0, atol=2e-7)
    trial = np.array([.0004])
    actual = np.linalg.norm(residual(trial))
    assert abs(model.taylor(trial, 2) - actual) < abs(model.taylor(trial, 1) - actual) / 10
    far = [.2]
    assert abs(model.predict(far) - np.linalg.norm(residual(far))) > .0001


def test_compensated_spot_matches_exact_optical_change(axial):
    system, x, y, _, _ = axial
    pupil = x[::35], y[::35]
    variables = [Variable(0, "curvature"), Variable(1, "curvature")]
    focus = Variable(2, "thickness")
    model = spot_differential(system, variables, [1e-6, 1e-6], *pupil,
                              compensators=[focus], compensator_steps=[.001])
    offsets = np.array([1e-5, -1e-5])
    values = [v.value(system) for v in variables + [focus]]

    def rms(move):
        trial = system_with_variables(system, variables + [focus], values + np.r_[offsets, move])
        rays = trace(trial, *pupil)
        return np.sqrt(np.var(rays.x[:, -1]) + np.var(rays.y[:, -1]))

    actual = rms((model.compensation @ offsets).item())
    assert abs(actual - model.nominal) < abs(rms(0.) - model.nominal) / 10
    assert model.predict(offsets) == pytest.approx(actual, abs=2e-9)
    assert abs(model.taylor(offsets, 2) - actual) < abs(model.taylor(offsets, 1) - actual) / 100


@pytest.mark.parametrize("weights", [[1., 1.], [1., 2.]])
def test_allocation_reaches_requested_rss_with_optical_retraces(axial, weights):
    system, x, y, _, _ = axial
    variables = [Variable(0, "curvature"), Variable(2, "thickness")]
    pupil = x[::35], y[::35]
    model = spot_differential(system, variables, [1e-6, .001], *pupil)
    budget = 1e-4
    limits = model.allocate(budget, weights)
    target = budget * np.asarray(weights) / np.linalg.norm(weights)
    np.testing.assert_allclose(np.max(model.sensitivity(-limits, limits), axis=1), target, rtol=1e-10)
    base = np.array([v.value(system) for v in variables])
    exact = []
    for offset in np.diag(limits):
        both = []
        for sign in (-1, 1):
            rays = trace(system_with_variables(system, variables, base + sign * offset), *pupil)
            both.append(np.sqrt(np.var(rays.x[:, -1]) + np.var(rays.y[:, -1])))
        exact.append(max(both) - model.nominal)
    np.testing.assert_allclose(exact, target, rtol=1e-4)


def test_degenerate_sensitivity():
    model = build_differential(lambda p: np.array([1., p[0] - p[1] - p[2]]), [.01], compensator_steps=[.01, .01])
    np.testing.assert_allclose(model.predict([[.1], [-.1]]), 1.)
    np.testing.assert_allclose(model.compensation @ [.1], [.05, .05])
    with pytest.raises(ValueError, match="unreachable"):
        build_differential(lambda p: np.array([1.]), [.01]).allocate(.1)
    with pytest.raises(ValueError, match="positive"):
        build_differential(lambda p: p, [0.])


def test_row_model_uses_exact_criterion_and_adjust_surface():
    from rtc.tolerance.criteria import Criterion
    from rtc.tolerance.perturb import perturb
    from rtc.tolerance.rows import Row

    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    row = Row("TTHI", 1, 2)
    criterion = Criterion("spot")
    model = row_differential(lens, [row], [.001], criterion)
    assert model.nominal == pytest.approx(criterion(lens), abs=1e-12)
    for thickness in (.01, -.01):
        exact = criterion(perturb(lens, row, thickness))
        assert model.predict([thickness]) == pytest.approx(exact, abs=1e-8)
