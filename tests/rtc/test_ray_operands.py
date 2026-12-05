import json
from pathlib import Path

import numpy as np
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


@pytest.mark.parametrize("case", ["sequential", "reflective", "folded"])
def test_ray_merit_jacobian_matches_central_design_differences(case):
    from rtc.analysis import ray_operands as ray

    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    backend.vary(1, "thickness" if case == "folded" else "radius", True)
    backend.vary(2, "thickness", True)
    backend.merit_clear()
    pupil = [.2, .35, -.31, .25]
    rows = {**dict.fromkeys(ray.HIT, [2, 2, *pupil]), **dict.fromkeys(ray.NORMAL, [2, 0, -.2, .42, 1]),
            **dict.fromkeys(ray.FAN, [0, 2, .8, 1., .6, .65]), **dict.fromkeys(ray.BOUNDS, [1, 3, *pupil, 1]),
            "WLEN": [0, 1], "PLEN": [0, 3, *pupil], "MNAI": [2, 1, 2, 0, 0], "MXAI": [2, 1, 2, 0, 0]}
    backend.merit_add([dict(type=k, params=v, weight=1., target=2.) for k, v in rows.items()])
    jac = backend.merit_jacobian()
    assert jac["differenced_rows"] == []
    analytic = np.asarray(jac["variable_effects"]["rows"])
    for j, key in enumerate(jac["variables"]):
        initial = backend.get_param(key)
        step = max(1e-7, abs(initial)*2e-5)
        backend.set_param(key, initial + step)
        plus = np.array([r["value"] for r in backend.merit_rows()])
        backend.set_param(key, initial - step)
        minus = np.array([r["value"] for r in backend.merit_rows()])
        backend.set_param(key, initial)
        np.testing.assert_allclose(analytic[:, j], (plus-minus)/(2*step), rtol=1e-3, atol=1e-5)


def test_small_fan_slope_requires_native_precision():
    from saos.protocol import ErrorCode, SaosError
    backend = RtcBackend(FIXTURES / "cases/sequential.zmx", standalone=True)
    backend.merit_clear()
    with pytest.raises(SaosError, match="ray-fan slope") as err:
        backend.merit_add([dict(type="DXDY",int2=3,data=[0.,0.,.41,-.22],weight=1.)])
        backend.merit_value()
    assert err.value.code == ErrorCode.BACKEND_UNSUPPORTED
