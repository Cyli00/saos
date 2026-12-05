import numpy as np
import pytest

from optim2_jacobian_check import make_problem, richardson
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
