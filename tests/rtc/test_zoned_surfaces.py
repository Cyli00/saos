"""分区二元面、波带片和曲面 Fresnel 的真机网格、三色实光线、光程及设计变量。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, psf, zoned
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend.rtc import RtcBackend

FIXTURES = Path(__file__).parents[1]/"fixtures"/"rtc"/"surfaces2"
CASES = {
    "BINARY_3": (1, 2, 3, 4, 14, 15, 16, 17),
    "BINARY_3_break": (3, 4, 18, 19, 20, 21),
    "BINARY_4": (13, 14, 15, 17, 18, 19, 20, 21, 22, 23, 25, 26, 27, 28),
    "BINARY_4_multi": (13, 21, 29, 30, 31, 33, 34, 35, 36),
    "ZONEPLAT_linear_second": (2, 3, 14, 15, 16),
    "ZONEPLAT": (2, 3, 14, 15, 16),
    "ZONEPLAT_linear": (2, 3, 14, 15, 16),
}

for name, params in (("XFRESNEL", (1, 2, 14, 15, 16, 17, 18)), ("CFRESNEL", (1, 2, 14, 15, 16, 17, 18)),
                     ("GEN_FRES", (1, 2, 14, 15, 16, 17, 19, 22))):
    CASES[name] = CASES[name+"_second"] = params


@pytest.fixture(params=CASES)
def zoned_lens(request, tmp_path):
    name = request.param
    data = json.loads((FIXTURES/f"{name}.json").read_text(encoding="utf-8"))
    path = tmp_path/f"{name}.zmx"
    path.write_text(data["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    return backend, data


def test_zoned_rays_phase_sag_and_focus(zoned_lens):
    backend, data = zoned_lens
    primary = OpticalSystem(backend.lens)
    surface = data.get("surface", 1)
    shape = primary.items[surface-1].shape
    grid = np.asarray(data["grid"])
    np.testing.assert_allclose(np.array(shape.sag(*grid[:, :2].T)).T, grid[:, 2:], atol=1e-11, rtol=0)
    if "sphs" in data:
        phase = [zoned.phase(shape.row(), x, y)[0] for x, y, _ in data["sphs"]]
        np.testing.assert_allclose(phase, np.array(data["sphs"])[:, 2], atol=1e-11, rtol=0)
    assert backend.operand("EFFL", 0, 2, []) == pytest.approx(data["effl"], rel=1e-9)
    for surf, hx, hy, px, py, *expected in data.get("paraxial", ()):
        actual = [backend.operand(op, surf, 2, [hx, hy, px, py]) for op in ("PARX", "PARY", "PATX", "PATY")]
        np.testing.assert_allclose(actual, expected, atol=1e-9, rtol=0)
    for surf, expected in data["trace"].items():
        batch = backend.trace_batch(data["rays"], int(surf))
        np.testing.assert_array_equal(np.column_stack((batch.error, batch.vignette)), np.asarray(expected)[:, :2])
        actual = np.column_stack((batch.x, batch.y, batch.z, batch.l, batch.m, batch.n))
        np.testing.assert_allclose(actual, np.asarray(expected)[:, 2:], atol=1e-9, rtol=0)
    rays = np.asarray(data["rays"])
    for wave, (um, _) in enumerate(primary.lens.active_wavelengths, 1):
        system = OpticalSystem(backend.lens, wavelength_um=um)
        for hx, hy in np.unique(rays[:, 1:3], axis=0):
            field = (rays[:, 1] == hx) & (rays[:, 2] == hy)
            select = field & (rays[:, 0] == wave)
            px, py = rays[select, 3:].T
            block = trace(system, px, py, hx, hy)
            sphere = psf.reference_sphere(primary, trace(primary, [0.], [0.], hx, hy))
            if "sphs" in data:
                opd, ok = psf.opd_from_trace(system, block, hx=hx, hy=hy, reference=sphere)
                assert np.all(ok)
                np.testing.assert_allclose(opd/(um*.001), np.array(data["opdx"])[select], rtol=0, atol=1e-6)
            else:
                with pytest.raises(NotImplementedError, match="Fresnel"):
                    psf.opd_from_trace(system, block, hx=hx, hy=hy, reference=sphere)
            if wave == primary.lens.primary_wave and (surface == 1 or "sphs" in data):
                expected = np.array(data["plen"])[field[rays[:, 0] == wave]]
                np.testing.assert_allclose(block.opl[:, -1]-block.opl[:, 0], expected, rtol=0, atol=1e-9)



def test_zoned_design_variables_move_rays_and_path(zoned_lens):
    backend, data = zoned_lens
    system = OpticalSystem(backend.lens)
    variables = [adtrace.Variable(data.get("surface", 1)-1, "param", i) for i in CASES[data["variant"]]]
    theta = np.array([v.value(system) for v in variables])
    px, py = [.15, -.39, .57, -.8], [.11, .11, -.02, .3]
    image = system.items[-1].index
    tangent = adtrace.trace_ad(system, px, py, variables, theta, .3, -.6).at(image)
    for j, var in enumerate(variables):
        step = 2e-6 * max(.01, abs(theta[j]))
        delta = np.zeros_like(theta)
        delta[j] = step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta+v*delta),
                             px, py, .3, -.6).at(image) for v in (1, -1))
        for key in ("x", "y", "l", "m", "opl"):
            difference = (plus[key]-minus[key])/(2*step)
            np.testing.assert_allclose(tangent[key].d[j], difference, rtol=4e-5, atol=2e-12/step,
                                       err_msg=f"{data['variant']} par{var.param} {key}")


@pytest.mark.parametrize("target,expected", [
    ("Binary3", {3: 100., 4: 1e6, 5: 1., 6: 1.}),
    ("Binary4", {1: 4., 2: 2., 3: 2., 13: 1., 21: 2., 29: 3., 37: 4., 40: 1.}),
    ("ZonePlate", {2: 1., 3: .6563, 13: 1.}),
    ("ExtendedFresnel", {13: 0., 14: 0.}),
    ("CylinderFresnel", {13: 0., 14: 0.}),
    ("GeneralizedFresnel", {13: 0., 14: 100.}),
])
def test_switch_type_restores_measured_defaults(target, expected, tmp_path):
    doc = json.loads((FIXTURES/"BINARY_3.json").read_text(encoding="utf-8"))
    native = doc["zmx"].replace("PWAV 2", "PWAV 3")
    path = tmp_path/"default.zmx"
    path.write_text(native, encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    backend.change_surface_type(1, "Standard")
    assert backend.change_surface_type(1, target) == target
    params = backend.lens.surface(1).params
    for key, value in expected.items():
        assert params.get(key, 0.) == value
    assert backend.trace_batch([[3, .1, -.2, .45, -.55]], 4).error[0] == 0
