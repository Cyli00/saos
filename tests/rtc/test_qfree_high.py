"""第5至20阶 Forbes 自由曲面的 OpticStudio 独立项、混合光线及处方导数。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, firstorder, geometry, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc"
POWERS = range(5, 21)


def _mixed(power):
    path = FIXTURES / "surfaces" / "QFREEFORM_high.json" if power == 8 else (
        FIXTURES / "surfaces2" / f"QFREEFORM_mixed{power}.json")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("power", POWERS)
def test_freeform_single_modes_against_opticstudio(power):
    probe = json.loads((FIXTURES / "surfaces2" / f"QFREEFORM_probe{power}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(_mixed(power)["zmx"])
    surface = lens.surface(1)
    surface.params = {p: v for p, v in surface.params.items() if p < 13}
    points = np.array(probe["points"])
    for col, coefficient, focal_length, *samples in probe["modes"]:
        if col:
            surface.params[col] = coefficient
        if len(points):
            measured = np.array(samples).reshape(-1, 3)
            np.testing.assert_allclose(np.column_stack(geometry.make(surface).sag(*points.T)), measured,
                                       rtol=0, atol=1e-12, err_msg=f"Par{col}")
        assert firstorder.effl(OpticalSystem(lens)) == pytest.approx(focal_length, rel=1e-9)
        surface.params.pop(col, None)


@pytest.mark.parametrize("power", POWERS)
def test_freeform_mixed_surface_and_image_rays_against_opticstudio(power):
    record = _mixed(power)
    lens = zmx.parse_text(record["zmx"])
    surface = geometry.make(lens.surface(1))
    grid = np.array(record["grid"])
    np.testing.assert_allclose(np.column_stack(surface.sag(*grid[:, :2].T)), grid[:, 2:], atol=1e-12, rtol=0)
    assert firstorder.effl(OpticalSystem(lens)) == pytest.approx(record["effl"], rel=1e-9)
    rays = np.array(record["rays"])
    for w, (um, _) in enumerate(lens.active_wavelengths, 1):
        system = OpticalSystem(lens, wavelength_um=um)
        for hx, hy in np.unique(rays[:, 1:3], axis=0):
            subset = (rays[:, 0] == w) & (rays[:, 1] == hx) & (rays[:, 2] == hy)
            block = trace(system, *rays[subset, 3:].T, hx, hy)
            for i, values in record["trace"].items():
                data = np.array(values)[subset]
                actual = block.at(int(i))
                np.testing.assert_array_equal(block.error, data[:, 0])
                np.testing.assert_array_equal(block.vig, data[:, 1])
                np.testing.assert_allclose(np.column_stack([actual[k] for k in ("x", "y", "z", "l", "m", "n")]),
                                           data[:, 2:], atol=1e-9, rtol=0)


@pytest.mark.parametrize("power", [5, 8, 20])
def test_freeform_image_derivatives_for_all_basis_coefficients(power):
    system = OpticalSystem(zmx.parse_text(_mixed(power)["zmx"]))
    columns = [1, 2, 4, *(col for col in sorted(system.items[0].surface.params) if col >= 13)]
    variables = [adtrace.Variable(0, "param", col) for col in columns]
    theta = np.array([v.value(system) for v in variables])
    px, py = [.4, -.74], [-.78, .43]
    image = system.items[-1].index
    result = adtrace.trace_ad(system, px, py, variables, theta, .3, -.6).at(image)
    for j, value in enumerate(theta):
        h = 2e-6 * max(abs(value), .1)
        delta = np.zeros_like(theta)
        delta[j] = h
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta + sign*delta),
                             px, py, .3, -.6).at(image) for sign in (1, -1))
        for k in ("x", "y", "l", "m", "opl"):
            expected = (plus[k] - minus[k]) / (2*h)
            np.testing.assert_allclose(result[k].d[j], expected, rtol=1e-5, atol=2e-13/h,
                                       err_msg=f"Par{columns[j]}, {k}")
