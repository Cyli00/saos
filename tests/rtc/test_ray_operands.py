import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded"])
def test_ray_merit_rows_on_native_prescription(case):
    data = json.loads((FIXTURES / "rtc" / "operands" / "rays" / f"{case}.json").read_bytes())
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for name, i, j, params, expected in data["rows"]:
        assert backend.operand(name, i, j, params) == pytest.approx(expected, rel=1e-9, abs=5e-11), (
            name, i, j, params)
    backend.merit_clear()
    backend.merit_add([{key: v for key, v in row.items() if key != "value"} for row in data["bounds"]])
    expected = [row["value"] for row in data["bounds"]]
    assert [row["value"] for row in backend.merit_rows()] == pytest.approx(expected, rel=1e-9, abs=5e-11)
