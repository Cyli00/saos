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
        def height(offset, op=op):
            trial = perturb(lens, Row(op, 1), offset)
            return trace(OpticalSystem(trial, wavelength), x, y, 0., .4).at(image)["y"]

        expected = (height(step) - height(-step)) / (2 * step)
        np.testing.assert_allclose(actual.d[j], expected, atol=1e-8, rtol=1e-6)


def test_as_built_merit_matches_uniform_wavefront_sensitivities():
    from rtc.analysis.wavefront import wavefront_rays
    from saos.backend.rtc import RtcBackend

    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    for surface in lens.surfaces:
        surface.solves.clear()
    lens.tolerances = [Row("TIND", 1, minimum=-.001, maximum=.001),
                       Row("TRAD", 2, minimum=-.07, maximum=.07)]
    backend = RtcBackend.from_lens(lens, recompute=False)
    backend.merit_clear()
    backend.merit_append([{"type": "ASBL", "params": [8, 2, 1], "weight": 1}])
    axis = (np.arange(8) + .5) / 4 - 1
    x, y = np.meshgrid(axis, axis)
    disk = x*x + y*y < 1
    total = 0.
    for row, h in zip(lens.tolerances, (1e-5, .01)):
        def opd(v, row=row):
            s = OpticalSystem(perturb(lens, row, v), lens.active_wavelengths[1][0])
            return wavefront_rays(s, x[disk], y[disk], experimental=True)

        gradient = (opd(h) - opd(-h)) / (2 * h)
        total += np.var(gradient) * (row.maximum - row.minimum)**2 / 12
    assert backend.merit_value() == pytest.approx(np.sqrt(total), abs=1e-7)


def test_sab_merit_crosschecks_codev_and_its_design_gradient():
    import json

    from saos.backend.rtc import RtcBackend
    from saos.backend.rtc_optim import Problem

    fixture = json.loads((FIXTURES / "rtc/desens/codev_sequential.json").read_text())
    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    lens.fields = [(0., 0., 1.)]
    lens.wavelengths = [(fixture["wavelength_nm"] * .001, 1.)]
    lens.num_waves = lens.num_fields = lens.primary_wave = 1
    lens.vignetting = []
    lens.surface(3).solves.clear()
    lens.tolerances = [Row("TIND", i, minimum=-.001, maximum=.001) for i in (1, 2)]
    backend = RtcBackend.from_lens(lens, recompute=False)
    backend.merit_clear()
    backend.merit_append([{"type": "SABR", "params": [32, 1, 1], "weight": 1.}])
    problem = Problem(backend, backend.merit, ["1.curvature", "3.thickness"])
    x = problem.values()
    nominal = problem.measure(x)
    assert nominal.merit**2 == pytest.approx(fixture["probes"]["both"]["sab_f"], abs=2e-8)
    jac, _ = problem.jacobian(nominal)
    for j, step in enumerate([2e-7, .0002]):
        h = np.zeros_like(x)
        h[j] = step
        expected = (problem.measure(x + h).r - problem.measure(x - h).r) / (2 * step)
        np.testing.assert_allclose(jac[:, j], expected, rtol=5e-4, atol=2e-6)


def test_as_built_wizard_trades_nominal_wavefront_for_uniform_glass_tolerance():
    from saos.backend.rtc import RtcBackend

    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    lens.tolerances = [Row("TIND", 1, minimum=-.001, maximum=.001)]
    lens.surface(3).solves.clear()
    b = RtcBackend.from_lens(lens, recompute=False)
    b.merit_wizard({"criterion": "as_built"})
    assert b.merit_rows()[-1]["type"] == "SABR"
    assert np.isfinite(b.merit_value())
    b.merit_wizard({"criterion": "as_built", "method": "sensitivity", "weight": 1})
    assert b.merit_rows()[-1]["type"] == "ASBL"
    assert b.merit_value() > 0


def test_sab_orthogonal_surface_decenters_and_compensator_travel():
    import json

    from rtc.analysis.wavefront import wavefront_rays
    from saos.backend.rtc import RtcBackend
    from saos.backend.rtc_desens import as_built

    fixture = json.loads((FIXTURES / "rtc/desens/codev_sequential.json").read_text())
    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    lens.fields = [(0., 0., 1.)]
    lens.wavelengths = [(fixture["wavelength_nm"] * .001, 1.)]
    lens.num_waves = lens.num_fields = lens.primary_wave = 1
    lens.vignetting = []
    lens.surface(3).solves.clear()
    lens.tolerances = [Row("TSDX", 1, minimum=-.02, maximum=.02), Row("TSDY", 2, minimum=-.02, maximum=.02)]
    backend = RtcBackend.from_lens(lens, recompute=False)
    actual = as_built(backend, 32, 1, 1, sab=True)**2
    assert actual == pytest.approx(fixture["probes"]["orthogonal_decenters"]["sab_f"], abs=1e-12)
    assert all(s.type == "STANDARD" for s in backend.lens.surfaces)
    rows = [Row("TIND", 1, minimum=-.001, maximum=.001), Row("COMP", 3, 0, -5., 5.)]
    lens.tolerances = rows
    nrd = 8
    axis = (np.arange(nrd) + .5) * 2 / nrd - 1
    x, y = np.meshgrid(axis, axis)
    disk = x*x + y*y < 1
    slopes = []
    for row, h in zip(rows, [1e-5, .001]):
        def opd(value, row=row):
            s = OpticalSystem(perturb(lens, row, value))
            w = wavefront_rays(s, x[disk], y[disk], experimental=True)
            return w - np.mean(w)
        slopes.append((opd(h) - opd(-h)) / (2*h))
    dt, dc = slopes
    compensated = dt - dc * np.dot(dt, dc) / np.dot(dc, dc)
    actual = as_built(RtcBackend.from_lens(lens, recompute=False), nrd, 1, 1)
    assert actual == pytest.approx(np.sqrt(np.mean(compensated**2) / 3) * .001, abs=1e-8)
    lens.tolerances[-1] = Row("COMP", 3, 0, -.0001, .0001)
    with pytest.raises(NotImplementedError, match="travel"):
        as_built(RtcBackend.from_lens(lens, recompute=False), nrd, 1, 1)


def test_codev_abc_reconstructs_every_recorded_aut_field_contribution():
    import json

    from rtc.tolerance.desens import sab_variance

    probes = json.loads((FIXTURES / "rtc/desens/codev_sequential.json").read_text())["probes"]
    for name, ref in probes.items():
        linear = np.asarray(ref["linear"])
        i, j = np.triu_indices(len(linear))
        upper = np.asarray(ref["upper_triangle"])
        residual = sab_variance(ref["nominal_variance"], upper[i == j], linear, upper[i != j])
        assert (ref["weight"] * residual)**2 == pytest.approx(ref["sab_f"], abs=5e-9), name


def test_tolerance_on_a_solved_thickness_follows_the_solve():
    from rtc.analysis.sampling import field_xy
    from rtc.analysis.wavefront import wavefront_rays
    from saos.backend.rtc import RtcBackend
    from saos.backend.rtc_desens import wavefront_sensitivities

    lens = zmx.parse(FIXTURES / "cases/sequential.zmx")
    assert lens.surface(3).solves["thickness"].kind == "MarginalRayHeight"
    lens.tolerances = [Row("TTHI", 3, 3, minimum=-.05, maximum=.05), Row("TIND", 1, minimum=-.001, maximum=.001)]
    backend = RtcBackend.from_lens(lens, recompute=False)
    _, _, blocks = wavefront_sensitivities(backend, 8, 2)
    axis = (np.arange(8) + .5) / 4 - 1
    x, y = np.meshgrid(axis, axis)
    disk = x*x + y*y < 1

    def opd(row, v):
        s = OpticalSystem(perturb(lens, row, v), lens.active_wavelengths[1][0])
        hx, hy = field_xy(s, 1)
        w = wavefront_rays(s, x[disk], y[disk], hx=hx, hy=hy, experimental=True)
        return w - w.mean()

    _, slopes = blocks[0]
    for j, (row, h) in enumerate(zip(lens.tolerances, (1e-4, 1e-6))):
        expected = (opd(row, h) - opd(row, -h)) / (2 * h)
        np.testing.assert_allclose(slopes[:, j], expected, rtol=1e-4, atol=1e-9)
    assert not np.any(slopes[:, 0]) and np.any(slopes[:, 1])
