"""沿 Alternate 的返回分支核对首面系数、后续球面与轴向间隔的切向。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace


def _read(kind):
    path = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces" / f"{kind}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize("kind", ["ALTERNAT", "ALTERNAO"])
def test_alternate_signed_path_to_each_surface(kind):
    record = _read(kind)
    lens = zmx.parse_text(record["zmx"])
    system = OpticalSystem(lens)
    rays = np.asarray(record["rays"])
    rays = rays[rays[:, 0] == lens.primary_wave]
    expected = np.array(record["plen_segments"]).T
    for hx, hy in np.unique(rays[:, 1:3], axis=0):
        mask = (rays[:, 1] == hx) & (rays[:, 2] == hy)
        block = trace(system, *rays[mask, 3:].T, hx, hy)
        np.testing.assert_allclose(block.opl[:, 1:] - block.opl[:, :1], expected[mask], rtol=0, atol=1e-9)


@pytest.mark.parametrize("kind,param", [("ALTERNAT", 2), ("ALTERNAO", 3)])
def test_alternate_design_derivatives_through_reverse_spheres(kind, param):
    system = OpticalSystem(zmx.parse_text(_read(kind)["zmx"]))
    variables = [adtrace.Variable(0, "param", param), adtrace.Variable(0, "curvature"),
                 adtrace.Variable(1, "curvature"), adtrace.Variable(1, "thickness")]
    steps = [3e-8, 3e-7, 3e-7, 6e-5]
    theta = np.array([v.value(system) for v in variables])
    px, py = [-0.45, 0.8], [0.6, -0.3]
    args = (0.3, -0.6)
    image = system.items[-1].index
    got = adtrace.trace_ad(system, px, py, variables, theta, *args).at(image)
    for j, step in enumerate(steps):
        inc = np.zeros_like(theta)
        inc[j] = step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta + s*inc), px, py, *args)
                       for s in (1, -1))
        assert np.all(plus.error == 0) and np.all(minus.error == 0)
        for key in ("x", "y", "l", "m", "opl"):
            diff = (plus.at(image)[key] - minus.at(image)[key]) / (2*step)
            np.testing.assert_allclose(got[key].d[j], diff, rtol=4e-5, atol=3e-11/step)
