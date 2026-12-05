import json
from pathlib import Path

import numpy as np
import pytest

from optim2_jacobian_check import make_problem, richardson
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_optim import Problem


POLYCHROMATIC = {"TRCX", "TRCY", "OPDX", "OPDM", "CVLT"}


@pytest.mark.parametrize(("case", "variables", "operands"), [
    ("sequential", ["1.curvature", "2.curvature"], POLYCHROMATIC),
    ("sequential-solve", ["1.curvature", "2.curvature"], POLYCHROMATIC),
    ("iris", ["1.curvature", "2.curvature"], POLYCHROMATIC),
    ("opd-solve", ["2.curvature"], {"CTVA", "CTGT", "REAY"}),
    ("model-glass", ["1.nd"], {"REAY", "OPDC", "EFFL"}),
    ("config-pickup", ["config.1.1"], {"CONF", "CTVA", "REAY"}),
    ("finite-real", ["1.curvature"], {"REAX", "TRAY", "ETVA", "ETLT"}),
    ("omnibus", ["2.par17"], {"REAX", "REAY"}),
])
def test_jacobian_matches_richardson_without_fallback(case, variables, operands, tmp_path):
    def load():
        full = make_problem(case, tmp_path)
        return Problem(full.backend, [r for r in full.rows if r.type in operands], variables)

    problem = load()
    base = problem.measure(problem.values())
    actual = np.vstack(problem.jacobian(base))
    assert not problem.differenced_rows
    np.testing.assert_array_equal(problem.values(), base.x)

    expected, uncertainty = richardson(problem, base, levels=14, fresh_problem=load if case == "opd-solve" else None)
    limit = np.maximum(1e-9, 1e-6 * abs(expected))
    assert np.all(uncertainty <= limit)
    assert np.all(abs(actual - expected) <= limit)


def test_backend_reports_numerical_rows_and_preserves_the_lens(tmp_path):
    backend = make_problem("sequential", tmp_path).backend
    backend.merit_clear()
    backend.vary(1, "thickness", True)
    backend.merit_add([
        {"type": "CTVA", "int1": 1, "weight": 1},
        {"type": "RAID", "int1": 2, "int2": 1, "data": [0., .25, 0., .6], "weight": 1},
    ])
    before = backend.get_param("1.thickness")
    hybrid = backend.merit_jacobian()
    reference = backend.merit_jacobian(method="difference")
    assert hybrid["differenced_rows"] == [2]
    assert reference["differenced_rows"] == [1, 2]
    np.testing.assert_allclose(hybrid["jacobian"], reference["jacobian"], rtol=3e-5, atol=1e-7)
    assert backend.get_param("1.thickness") == before


@pytest.mark.parametrize(("name", "param"), [
    ("GRID_SAG", "grid16"), ("GRID_PHA", "grid16"),
    ("CUSPLINE", "par7"), ("XCUSPLIN", "par19"), ("QFREEFORM_mixed20", "par241"),
    ("POLYNOMI_angle", "par1"), ("BINARY_3", "par15"), ("BINARY_4", "par18"),
    ("ZONEPLAT", "par14"), ("XFRESNEL", "par16"), ("CFRESNEL", "par16"),
    ("GEN_FRES", "par19"), ("PERIODIC", "par1"), ("ODDCOSIN", "par32"),
    ("ABCDSURF", "par1"), ("RETROREF", "thickness"),
])
def test_surface_coefficient_jacobian_against_central_difference(name, param, tmp_path):
    fixture = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces2" / f"{name}.json"
    path = tmp_path / f"{name}.zmx"
    path.write_text(json.loads(fixture.read_bytes())["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    backend.merit_clear()
    backend.vary(1, param, True)
    backend.merit_add([
        {"type": op, "int1": backend.surface_count() - 1, "int2": 2, "weight": 1,
         "data": [.3, -.6, px, py]}
        for px, py in ((.16, .32), (.4, -.78), (-.74, .43), (-.12, .14))
        for op in ("REAX", "REAY")
    ])
    if name == "XCUSPLIN":
        backend.merit_add([{"type": "SSAG", "int1": 1, "weight": 1, "data": [.3, -.6]}])
    key = f"1.{param}"
    center = backend.get_param(key)
    jac = backend.merit_jacobian()
    assert jac["differenced_rows"] == ([len(backend.merit_rows())] if name == "XCUSPLIN" else [])
    column = np.array(jac["jacobian"])[:, jac["variables"].index(key)]
    h = 1e-5 * max(1., abs(center))
    values = []
    for sign in (1, -1):
        backend.set_param(key, center + sign*h)
        values.append(np.array([row["value"] for row in backend.merit_rows()]))
    central = (values[0] - values[1]) / (2*h)
    assert np.max(abs(central)) > 1e-8
    np.testing.assert_allclose(column, central, atol=1e-9, rtol=1e-6)


@pytest.mark.parametrize("data", ["Wavefront", "SpotRadius"])
def test_trial_point_without_an_exit_pupil_is_a_failed_measurement(data):
    backend = RtcBackend(Path(__file__).parents[1] / "fixtures/cases/sequential.zmx", standalone=True)
    for s in (1, 2, 3):
        backend.vary(s, "curvature", True)
    backend.merit_clear()
    backend.merit_wizard({"data": data})
    problem = Problem(backend, backend.merit, ["1.curvature", "2.curvature", "3.curvature"])
    assert problem.measure(np.array([10., -10., 10.])) is None


def test_angle_rows_after_a_coordinate_break_use_the_reference_frame():
    backend = RtcBackend(Path(__file__).parents[1] / "fixtures/cases/folded.zmx", standalone=True)
    backend.merit_clear()
    for s, param in ((5, "curvature"), (6, "curvature"), (4, "par3")):
        backend.vary(s, param, True)
    backend.merit_add([
        {"type": "RAIN", "int1": 5, "int2": 1, "data": [0., 1., 0., .7], "weight": 1},
        {"type": "NORD", "int1": 5, "int2": 0, "data": [.5, .3, 0.], "weight": 1},
    ])
    hybrid = backend.merit_jacobian()
    reference = backend.merit_jacobian(method="difference")
    assert hybrid["differenced_rows"] == []
    np.testing.assert_allclose(hybrid["jacobian"], reference["jacobian"], rtol=3e-5, atol=1e-7)
