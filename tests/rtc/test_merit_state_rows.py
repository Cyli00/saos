import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

STATE = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "operands" / "state"


def replay(backend, group):
    backend.merit_clear()
    backend.merit_append([dict(zip(("type", "params", "target", "weight"), row[:4])) for row in group["rows"]])
    actual = {r["row"]: r for r in backend.merit_rows()}
    for i, row in enumerate(group["rows"], 1):
        if row[4] == "BLNK":
            assert i not in actual
        elif row[4] != "CONF":
            value = actual[i]["value"]
            if isinstance(row[5], str):
                assert value is None
            else:
                assert value == pytest.approx(row[5], rel=1e-9, abs=1e-12)
                assert actual[i]["contribution"] == pytest.approx(row[6], rel=2e-9, abs=1e-12)
    assert backend.merit_value() == pytest.approx(group["merit"], rel=1e-9)


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_multi_configuration_cells_and_disabled_operand(case):
    groups = json.loads((STATE / f"{case}.json").read_bytes())["groups"]
    backend = RtcBackend(STATE / f"{case}.zmx", standalone=True)
    for name in ("mce", "mce_bounds", "off"):
        replay(backend, groups[name])
        assert backend.current_configuration() == 1


def test_derivative_of_remote_mce_cell_and_boundaries():
    backend = RtcBackend(STATE / "sequential.zmx", standalone=True)
    backend.vary_config([1], [2], True)
    backend.merit_clear()
    backend.merit_append([{"type": op, "params": [1, j], "target": 8.} for op, j in
                          (("MCOV", 1), ("MCOV", 2), ("MCOG", 2), ("MCOL", 2))])
    report = backend.merit_jacobian()
    np.testing.assert_allclose(report["jacobian"], [[0.], [1.]], atol=1e-9)
    np.testing.assert_allclose(report["constraints"]["jacobian"], [[1.], [-1.]], atol=1e-9)
    assert backend.current_configuration() == 1
    assert not report["differenced_rows"]
