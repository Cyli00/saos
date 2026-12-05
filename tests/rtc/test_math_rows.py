import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "folded"])
def test_recorded_math_merit_rows(case):
    truth = json.loads((FIXTURES / "rtc" / "operands" / "math" / f"{case}.json").read_bytes())
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for name in ("finite", "division", "small", "math"):
        group = truth["groups"][name]
        specs = [dict(zip(("type", "params", "target", "weight"), r[:4])) for r in group["rows"]]
        backend.merit_clear()
        backend.merit_append(specs)
        actual = backend.merit_rows()
        for row, expected in zip(actual, group["rows"], strict=True):
            if expected[4] == "inf":
                assert row["value"] is None and "ASIN" in row["error"]
            else:
                assert row["value"] == pytest.approx(expected[4], rel=1e-9, abs=1e-15), (case, expected)
            if name != "math":
                assert row["contribution"] == pytest.approx(expected[5], rel=1e-9, abs=1e-15)
        if name != "math":
            assert backend.merit_value() == pytest.approx(group["merit"], rel=1e-9)


@pytest.mark.parametrize("case", ["sequential", "folded"])
def test_math_jacobian_of_variable_referenced_by_later_rows(case):
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    backend.merit_clear()
    backend.vary(1, "curvature", True)
    backend.set_param("1.curvature", .03)
    rows = [{"type": "CVVA", "int1": 1}, {"type": "CONS", "target": -.2, "weight": 0.}]
    for op in ("ACOS", "ASIN", "ATAN", "COSI", "SINE", "TANG"):
        rows.extend({"type": op, "int1": 1, "int2": flag} for flag in (0, 1))
    for op in ("ABSO", "SQRT", "RECI", "LOGE", "LOGT", "OPVA"):
        rows.append({"type": op, "int1": 1})
    for op in ("MAXX", "MINN", "OSUM", "QSUM", "EQUA", "DIFF", "SUMM", "PROD", "DIVI"):
        rows.append({"type": op, "int1": 1, "int2": 2})
    for op in ("PROB", "DIVB"):
        rows.append({"type": op, "params": [1, 0, -3.]})
    for op in ("ABGT", "ABLT", "OPGT", "OPLT"):
        rows.append({"type": op, "int1": 1, "target": .05})
    backend.merit_append(rows)
    analytic = backend.merit_jacobian()
    def values(radius):
        backend.set_param("1.curvature", radius)
        return np.array([r["value"] for r in backend.merit_rows()])
    step = 1e-7
    numerical = (values(.03+step)-values(.03-step))/(2*step)
    np.testing.assert_allclose(np.array(analytic["variable_effects"]["rows"])[:, 0], numerical, rtol=1e-7, atol=1e-8)
    np.testing.assert_allclose(np.array(analytic["constraints"]["jacobian"])[:, 0], [1., -1., 1., -1.])
    assert not analytic["differenced_rows"]


@pytest.mark.parametrize("case", ["sequential", "folded"])
def test_forward_control_rows_preserve_values_and_merit_weights(case):
    groups = json.loads((FIXTURES / "rtc" / "operands" / "math" / f"{case}.json").read_bytes())["groups"]
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for name in ("GOTO", "ENDX", "SKIN", "SKIS", "goto_3", "goto_9", "usym"):
        group = groups[name]
        backend.merit_clear()
        backend.merit_append([dict(zip(("type", "params", "target", "weight"), r[:4])) for r in group["rows"]])
        for row, expected in zip(backend.merit_rows(), group["rows"], strict=True):
            if isinstance(expected[4], float):
                assert row["value"] == expected[4]
                assert row["contribution"] == pytest.approx(expected[5], rel=1e-9)
            elif expected[0] != "USYM":
                assert row["value"] is None
        assert backend.merit_value() == pytest.approx(group["merit"], rel=1e-9)

    backend.merit_clear()
    backend.vary(1, "curvature", True)
    backend.merit_append([
        {"type": "CVVA", "int1": 1, "weight": 0.}, {"type": "GOTO", "int1": 4},
        {"type": "OPVA", "int1": 1, "weight": 8.}, {"type": "OPVA", "int1": 1, "weight": 4.},
    ])
    jacobian = backend.merit_jacobian()
    assert jacobian["rows"] == [4]
    np.testing.assert_allclose(jacobian["jacobian"], [[2.]])


@pytest.mark.parametrize("kind", ["ENDX", "GOTO"])
def test_skipped_unimplemented_operand_survives_save_and_reload(kind, tmp_path):
    c = "sequential"
    truth = json.loads((FIXTURES / "rtc" / "operands" / "math" / f"{c}.json").read_bytes())["groups"][kind]
    specs = [dict(zip(("type", "params", "target", "weight"), r[:4])) for r in truth["rows"]]
    specs[2].update(type="CMFV", params=[1, 0])
    b = RtcBackend(FIXTURES / "cases" / f"{c}.zmx", standalone=True)
    b.merit_clear()
    b.merit_append(specs)
    path = tmp_path / "skip.zmx"
    b.save_as(path)
    loaded = RtcBackend(path, standalone=True)
    assert loaded.merit_rows()[2]["type"] == "CMFV"
    assert loaded.merit_rows()[2]["value"] == truth["rows"][2][4]
    assert loaded.merit_value() == pytest.approx(truth["merit"])
