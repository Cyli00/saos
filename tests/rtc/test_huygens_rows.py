import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_huygens_merit_rows(case):
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for group in ("extra", "diagnostics", "huygens"):
        rows = json.loads((FIXTURES / "rtc" / "operands" / group / f"{case}.json").read_bytes())["rows"]
        for name, int1, int2, params, expected in rows:
            if name.startswith(("MTH", "CEH")):
                tolerance = 5e-13 if name.startswith("CEH") else 1e-10
                assert backend.operand(name, int1, int2, params) == pytest.approx(
                    expected, rel=1e-9, abs=tolerance), (name, int1, int2, params)
