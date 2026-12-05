"""回放 Polynomial 的斜入射、第二面与反射后传播，以及矢高法线选项。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, geometry, zmx
from rtc.system import OpticalSystem
from rtc.trace import launch, trace
from saos.backend import rtc_lens
from saos.backend.rtc import RtcBackend


DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces2"


def record(name):
    return json.loads((DATA / f"POLYNOMI_{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ("angle", "second", "mirror_second"))
def test_opticstudio_polynomial_image_and_paraxial_rays(name, tmp_path):
    native = record(name)
    lens = zmx.parse_text(native["zmx"])
    path = tmp_path / "roundtrip.zmx"
    rtc_lens.write(lens, path)
    backend = RtcBackend(path, standalone=True)
    shape = geometry.make(lens.surface(native.get("surface", 1)))
    grid = np.asarray(native["grid"])
    np.testing.assert_allclose(np.column_stack(shape.sag(*grid[:, :2].T)), grid[:, 2:], rtol=0, atol=1e-12)
    assert backend.operand("EFFL", 0, lens.primary_wave, []) == pytest.approx(native["effl"], rel=1e-9)
    for surface, hx, hy, px, py, *expected in native["paraxial"]:
        got = [backend.operand(op, surface, 2, [hx, hy, px, py]) for op in ("PARX", "PARY", "PATX", "PATY")]
        np.testing.assert_allclose(got, expected, rtol=0, atol=1e-9)
    for surf, expected in native["trace"].items():
        batch = backend.trace_batch(native["rays"], int(surf))
        values = np.column_stack([getattr(batch, name) for name in ("error", "vignette", "x", "y", "z", "l", "m", "n")])
        np.testing.assert_allclose(values, expected, rtol=0, atol=1e-9)


def test_polynomial_sag_normals_use_the_gradient_at_the_intercept():
    native = record("angle")
    system = OpticalSystem(zmx.parse_text(native["zmx"]), sag_normals=True)
    rays = np.array(native["rays"])[-5:]
    _, hx, hy, px, py = rays.T
    _, _, _, incident = launch(system, px, py, hx, hy)
    block = trace(system, px, py, hx, hy).at(1)
    out = np.column_stack([block[k] for k in ("l", "m", "n")])
    normal = system.items[0].n_after*out-incident
    np.testing.assert_allclose(-normal[:, 0]/normal[:, 2], .012*block["x"], rtol=0, atol=2e-14)
    gold = np.array(native["trace"]["1"])[-5:]
    np.testing.assert_allclose(np.column_stack([block[k] for k in ("x", "y", "z")]), gold[:, 2:5], rtol=0, atol=1e-13)
    assert np.max(abs(out-gold[:, 5:8])) > 5e-8


def test_polynomial_propagates_upstream_and_coefficient_tangents():
    system = OpticalSystem(zmx.parse_text(record("second")["zmx"]))
    variables = [adtrace.Variable(0, "curvature"), adtrace.Variable(0, "thickness"),
                 *(adtrace.Variable(1, "param", column) for column in range(1, 9))]
    theta = np.array([v.value(system) for v in variables])
    args = ([.31, -.65], [.56, .4], [.9, -.8], [-.55, .3])
    got = adtrace.trace_ad(system, *args[:2], variables, theta, *args[2:]).at(4)
    steps = (2e-7, 2e-5) + (3e-6, 2e-7, 1e-8, 6e-10)*2
    for j, h in enumerate(steps):
        step = np.zeros_like(theta)
        step[j] = h
        hi, lo = [trace(adtrace.system_with_variables(system, variables, theta+sign*step), *args).at(4)
                  for sign in (1, -1)]
        for key in ("x", "y", "l", "m"):
            np.testing.assert_allclose(got[key].d[j], (hi[key]-lo[key])/(2*h), atol=4e-7, rtol=2e-6)
