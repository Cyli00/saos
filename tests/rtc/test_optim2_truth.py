"""从原生处方重放优化向导，逐终点核对 OpticStudio 实测的评价函数。"""

import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "optim2"


@pytest.mark.parametrize("case", ["sequential", "reflective", "iris", "folded", "sequential_full", "sequential_full_solve", "reflective_full", "iris_full", "folded_full", "mixed", "non_sequential"])
def test_replay_native_optimization_endpoints(case, tmp_path):
    truth = json.loads((FIXTURES / f"{case}.json").read_bytes())
    backend = RtcBackend(None, standalone=True)
    try:
        for method, lens in [("start", truth["start"]), *truth["runs"].items()]:
            path = tmp_path / f"{method}.zmx"
            path.write_text(lens["zmx"], encoding="utf-16")
            if case in ("mixed", "non_sequential"):
                with pytest.raises(SaosError) as caught:
                    backend.load(path)
                assert caught.value.code == ErrorCode.BACKEND_UNSUPPORTED
                continue
            backend.load(path)
            assert backend.merit_value() == pytest.approx(lens["merit"], rel=1e-9, abs=1e-12), method
    finally:
        backend.close()


@pytest.mark.parametrize("case", ["sequential", "reflective"])
def test_replay_saved_global_candidates(case, tmp_path):
    truth = json.loads((FIXTURES / f"{case}.json").read_bytes())
    path = tmp_path / "start.zmx"
    path.write_text(truth["start"]["zmx"], encoding="utf-16")
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        for method in ("global", "hammer"):
            retained = truth["runs"][method]["retained"]
            for candidate in retained["candidates"]:
                for key, value in zip(retained["keys"], candidate["x"], strict=True):
                    backend.set_param(key, value)
                assert backend.merit_value() == pytest.approx(candidate["merit"], rel=1e-9, abs=1e-12)
            assert min(x["merit"] for x in retained["candidates"]) == pytest.approx(truth["runs"][method]["merit"], rel=1e-9)
    finally:
        backend.close()
