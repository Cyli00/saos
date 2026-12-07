from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from rtc import dual as D
from rtc import zmx
from rtc.adtrace import Variable, trace_ad
from rtc.optimize import Design
from rtc.system import OpticalSystem
from rtc.trace import trace

FIX = Path(__file__).resolve().parent / "fixtures"
CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"


def test_constant_and_parameter_duals_combine_along_the_parameter_axis():
    rays = np.array([1.0, 2.0])
    c = D.Dual.param(0.5, 0, 2)
    x = D.Dual(rays, np.zeros((2, 2)))
    out = c * x + D.Dual.konst(1.0)
    assert out.v.tolist() == [1.5, 2.0]
    assert out.d.tolist() == [[1.0, 2.0], [0.0, 0.0]]
    assert (D.Dual.konst(3.0) + c).d.tolist() == [1.0, 0.0]


def test_ad_jacobian_matches_central_differences_on_a_batch_of_rays():
    lens = zmx.parse(FIX / "lenses" / "piA-r012.zmx")
    system = OpticalSystem(lens, wavelength_um=lens.active_wavelengths[0][0], config=1)
    item = {it.index: k for k, it in enumerate(system.items)}
    image = system.items[-1].index
    variables = [Variable(item[4], "curvature"), Variable(item[5], "curvature"),
                 Variable(item[10], "param", 2), Variable(item[10], "param", 3),
                 Variable(item[image - 1], "thickness")]
    design = Design(system, variables)
    theta = design.values()
    assert theta[2] == 0.0 and theta[3] == 0.0
    grid = np.linspace(-1.0, 1.0, 5)
    px, py = (a.ravel() for a in np.meshgrid(grid, grid))
    inside = px * px + py * py <= 1.0
    px, py = px[inside], py[inside]

    got = trace_ad(system, px, py, variables, theta).at(image)
    real = trace(system, px, py).at(image)
    for axis in ("x", "y"):
        np.testing.assert_allclose(got[axis].v, real[axis], rtol=0, atol=1e-12)
    for i in range(len(variables)):
        h = 1e-3 if variables[i].field == "param" else 1e-6 * max(1.0, abs(theta[i]))
        up, down = theta.copy(), theta.copy()
        up[i] += h
        down[i] -= h
        plus, minus = trace(design.system_with(up), px, py).at(image), trace(design.system_with(down), px, py).at(image)
        for axis in ("x", "y"):
            fd = (plus[axis] - minus[axis]) / (2 * h)
            assert np.abs(fd).max() > 0, (variables[i], axis)
            np.testing.assert_allclose(got[axis].d[i], fd, rtol=0, atol=1e-4 * np.abs(fd).max())


def test_system_with_moves_the_vertices_after_a_changed_thickness():
    lens = zmx.parse(FIX / "lenses" / "piA-r012.zmx")
    system = OpticalSystem(lens, wavelength_um=lens.active_wavelengths[0][0], config=1)
    k = 3
    design = Design(system, [Variable(k, "thickness")])
    moved = design.system_with([system.items[k].thickness + 0.5])
    before = [it.vertex_z for it in system.items]
    after = [it.vertex_z for it in moved.items]
    assert after[: k + 1] == before[: k + 1]
    assert after[k + 1:] == pytest.approx([z + 0.5 for z in before[k + 1:]], abs=1e-12)
    assert moved.image_z == pytest.approx(system.image_z + 0.5, abs=1e-12)


def _central_differences(design, theta, i, px, py, image, h):
    up, down = theta.copy(), theta.copy()
    up[i] += h
    down[i] -= h
    plus, minus = trace(design.system_with(up), px, py).at(image), trace(design.system_with(down), px, py).at(image)
    return {axis: (plus[axis] - minus[axis]) / (2 * h) for axis in ("x", "y")}


def test_tilt_tangent_of_a_surface_without_its_own_tilt_matches_central_differences():
    from rtc.adtrace import trace_at

    system = OpticalSystem(zmx.parse(CASES / "folded.zmx"))
    k = next(i for i, it in enumerate(system.items) if i and it.type != "COORDBRK" and it.surface.before is None)
    variables = [Variable(k, "before", p) for p in (1, 2, 3)]
    design = Design(system, variables)
    theta = design.values()
    px, py = np.array([0., .5, -.3]), np.array([.5, 0., .4])
    image = system.items[-1].index
    got = trace_at(system, px, py, variables).at(image)
    for i in range(len(variables)):
        fd = _central_differences(design, theta, i, px, py, image, 1e-6)
        for axis in ("x", "y"):
            np.testing.assert_allclose(got[axis].d[i], fd[axis], rtol=0, atol=1e-6 * max(1., np.abs(fd[axis]).max()))


def test_working_f_number_pupil_tangent_with_coordinate_breaks_matches_central_differences():
    from rtc.adtrace import trace_at

    lens = zmx.parse(CASES / "folded.zmx")
    lens.raw["PICB"] = "PICB 0"
    lens.aperture_type, lens.aperture_value = "WFNO", 5.
    system = OpticalSystem(lens)
    assert system.consider_breaks
    k = next(i for i, it in enumerate(system.items) if i and it.surface.curvature)
    variables = [Variable(k, "curvature")]
    design = Design(system, variables)
    px, py = np.array([0., .7]), np.array([1., -.7])
    image = system.items[-1].index
    got = trace_at(system, px, py, variables).at(image)
    fd = _central_differences(design, design.values(), 0, px, py, image, 1e-7)
    for axis in ("x", "y"):
        np.testing.assert_allclose(got[axis].d[0], fd[axis], rtol=0, atol=1e-6 * np.abs(fd[axis]).max())
