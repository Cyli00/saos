import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded"])
def test_ghost_rows_against_opticstudio(case):
    recording = json.loads((FIXTURES / "rtc" / "operands" / "ghost" / f"{case}.json").read_bytes())
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for name, first, second, data, expected in recording["rows"]:
        auto_vignetting = name == "GAOI" and data[5] == 1 and (case != "sequential" or any(data[:2]))
        posed_magnification = case == "folded" and name == "GPIM" and data[0] == 2 and expected != 0.
        if auto_vignetting or posed_magnification:
            with pytest.raises(SaosError) as exc:
                backend.operand(name, first, second, data)
            assert exc.value.code == ErrorCode.BACKEND_UNSUPPORTED
        else:
            assert backend.operand(name, first, second, data) == pytest.approx(expected, rel=1e-9, abs=1e-10), (
                name, first, second, data)


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_ghost_jacobian_against_central_differences(case):
    import numpy as np

    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    backend.merit_clear()
    for name in ("thickness", "curvature"):
        backend.vary(1, name, True)
    for name in ("GPRX", "GPRY", "GPSX", "GPSY", "GAOI", "GPRT", "GPIM"):
        data = [0.2, -.3, .34, -.45, -3] if name != "GPIM" else [1.]
        backend.merit_add([{"type": name, "int1": 2, "int2": 1, "data": data, "weight": 1.}])
    for mode in (0., 2.):
        backend.merit_add([{"type": "GPIM", "int1": 2, "int2": 1, "data": [mode], "weight": 1.}])
    if case == "sequential":
        backend.merit_add([{"type": "GAOI", "int1": 2, "int2": 1, "data": [0, 0, .34, -.45, -1, 1], "weight": 1.}])
    result = backend.merit_jacobian()
    assert result["differenced_rows"] == [6]
    for j, key in enumerate(result["variables"]):
        center = backend.get_param(key)
        step = max(2e-8, abs(center)*2e-6)
        try:
            backend.set_param(key, center + step)
            upper = np.array([r["value"] for r in backend.merit_rows()])
            backend.set_param(key, center - step)
            lower = np.array([r["value"] for r in backend.merit_rows()])
        finally:
            backend.set_param(key, center)
        np.testing.assert_allclose(np.array(result["jacobian"])[:, j], (upper-lower)/(2*step), rtol=2e-5, atol=2e-8)


def test_axial_ghost_auto_vignetting_uses_native_pupil_radius():
    factors = json.loads((FIXTURES / "rtc" / "operands" / "ghost" / "vignetting.json").read_bytes())
    backend = RtcBackend(FIXTURES / "cases" / "sequential.zmx", standalone=True)
    for pair in ((2, 1), (3, 1), (3, 2), (4, 2)):
        key = f"sequential-{pair[0]}-{pair[1]}"
        vx, vy = factors[key]["field_factors"][0][2:4]
        for px, py in ((.34, -.45), (-.63, .25), (0., 1.)):
            expected = backend.operand("GAOI", *pair, [0., 0., px*(1.-vx), py*(1.-vy), -1., 0.])
            actual = backend.operand("GAOI", *pair, [0., 0., px, py, -1., 1.])
            assert actual == pytest.approx(expected, rel=1e-10)
