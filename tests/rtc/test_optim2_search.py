from pathlib import Path

import numpy as np
import pytest

from saos.backend import rtc_optim
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


def thickness_problem(tmp_path):
    case = Path(__file__).parents[1] / "fixtures/cases/sequential.zmx"
    path = tmp_path / "start.zmx"
    path.write_bytes(case.read_bytes())
    backend = RtcBackend(path, standalone=True)
    backend.merit_clear()
    for key in backend.variables():
        i, field = key.split(".")
        backend.vary(int(i), field, False)
    backend.vary(1, "thickness", True)
    return backend


def test_orthogonal_sampling_observes_nonlinear_constraints(tmp_path):
    backend = thickness_problem(tmp_path)
    backend.set_param("1.thickness", 3.5)
    backend.merit_add(
        [{"type": "CTVA", "int1": 1, "target": 2, "weight": 1}, {"type": "CTGT", "int1": 1, "target": 3, "weight": 1}]
    )
    run = backend.optimize("auto", algorithm="od", max_seconds=20)
    assert run["algorithm"] == "od"
    assert run["improved"]
    assert run["violation"]["after"] <= rtc_optim.FEASIBLE_TOL
    assert backend.get_param("1.thickness") == pytest.approx(3.0, abs=1e-6)


def test_escape_search_leaves_an_exact_zero_and_ranks_original_merits(tmp_path):
    backend = thickness_problem(tmp_path)
    backend.set_param("1.thickness", 5.0)
    backend.merit_add(
        [
            {"type": "CTVA", "int1": 1, "weight": 0},
            {"type": "CONS", "target": 5.0, "weight": 0},
            {"type": "CONS", "target": 5.6, "weight": 0},
            {"type": "DIFF", "int1": 1, "int2": 2, "weight": 0},
            {"type": "DIFF", "int1": 1, "int2": 3, "weight": 0},
            {"type": "PROD", "int1": 4, "int2": 5, "weight": 1},
        ]
    )
    problem = backend._problem()
    points = []

    def progress(entry):
        if "systems" in entry:
            points.append(entry["systems"])

    result = rtc_optim.search(
        problem,
        "escape",
        max_seconds=20,
        substitutes={},
        seed=3,
        local_iterations=20,
        on_progress=progress,
        should_cancel=lambda: len(points) >= 10,
        checkpoint_s=0.01,
    )
    assert result["stopped_by"] == "cancel"
    assert backend.get_param("1.thickness") == pytest.approx(5.0)
    assert result["best"].merit == pytest.approx(0.0)
    assert result["checkpoints"]
    assert any(np.allclose(c.x, [5.6], atol=1e-5) and c.merit < 1e-7 for c in result["kept"])


def test_start_point_that_cannot_be_applied_is_skipped():
    backend = RtcBackend(Path(__file__).parents[1] / "fixtures/cases/sequential.zmx", standalone=True)
    for s in (1, 2, 3):
        backend.vary(s, "curvature", True)
    backend.merit_clear()
    backend.merit_wizard({"data": "SpotRadius"})
    problem = rtc_optim.Problem(backend, backend.merit, ["1.curvature", "2.curvature", "3.curvature"])
    before = problem.values()
    flat = np.zeros(3)
    with pytest.raises(SaosError) as refused:
        rtc_optim.local(problem, start=flat, iterations=3)
    assert refused.value.code == ErrorCode.BAD_ARGS
    assert rtc_optim._local_task(problem, flat, {}, 3, 5.) is None
    np.testing.assert_array_equal(problem.values(), before)
