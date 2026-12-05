"""从 OpticStudio 存盘回放面形、实际光线和近轴量，并沿相同的光路做中心差分。"""

import json
from pathlib import Path

import numpy as np
import pytest

import case_variants
from rtc import adtrace, geometry, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos import prescription
from saos.backend.rtc import RtcBackend
from surface_truth import VARIANTS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces"
VERIFIED = ("ODDASPHE", "XASPHERE", "XOSPHERE", "XPOLYNOM", "XPOLYNOM_low", "TILTSURF",
            "QED_TYPE_bfs", "QED_TYPE_con", "QED_TYPE_bfs_high", "QED_TYPE_con_high",
            "QED_TYPE_bfs_base", "QED_TYPE_con_base")
COLUMNS = ("x", "y", "z", "l", "m", "n")


@pytest.mark.parametrize("name", VERIFIED)
def test_opticstudio_sag_normals_batch_rays_and_focal_length(name, tmp_path):
    record = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(record["zmx"])
    grid = np.array(record["grid"])
    shape = geometry.make(lens.surface(1))
    np.testing.assert_allclose(np.asarray(shape.sag(*grid[:, :2].T)).T, grid[:, 2:], rtol=0, atol=1e-10)
    path = tmp_path / "surface.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    assert backend.operand("EFFL", 0, lens.primary_wave, []) == pytest.approx(record["effl"], rel=1e-9)
    for k, values in record["trace"].items():
        batch = backend.trace_batch(record["rays"], int(k))
        expected = np.array(values)
        np.testing.assert_array_equal(batch.error, expected[:, 0])
        np.testing.assert_array_equal(batch.vignette, expected[:, 1])
        for j, key in enumerate(COLUMNS, 2):
            np.testing.assert_allclose(getattr(batch, key), expected[:, j], rtol=0, atol=1e-9)


@pytest.mark.parametrize("name,columns", [
    ("ODDASPHE", (1, 2, 3, 8)), ("XASPHERE", (14, 15, 16, 21, 254)),
    ("XOSPHERE", (14, 15, 16, 17, 254)), ("XPOLYNOM", (14, 17, 18, 19, 26, 244)),
    ("TILTSURF", (1, 2)), ("QED_TYPE_bfs_high", (15, 16, 19, 26, 31)),
    ("QED_TYPE_con_high", (15, 16, 19, 26, 31)),
])
def test_image_ray_coefficient_derivatives(name, columns):
    record = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    system = OpticalSystem(zmx.parse_text(record["zmx"]))
    px, py = [0.37, 0.0], [-0.71, 0.99]
    variables = [adtrace.Variable(0, "param", p) for p in columns]
    theta = np.array([v.value(system) for v in variables])
    got = adtrace.trace_ad(system, px, py, variables, theta).at(4)
    for j, variable in enumerate(variables):
        step = 2e-7 * max(abs(theta[j]), 0.01)
        if name == "ODDASPHE":
            step /= 5 ** (variable.param - 1)
        scale = np.zeros_like(theta)
        scale[j] = step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta + sign * scale), px, py).at(4)
                       for sign in (1, -1))
        for key in ("x", "y", "l", "m"):
            difference = (plus[key] - minus[key]) / (2 * step)
            np.testing.assert_allclose(got[key].d[j], difference, rtol=5e-5, atol=2e-6 / max(1e-6, step / 2e-9))


@pytest.mark.parametrize("name", ["ODDASPHE", "XASPHERE", "XOSPHERE", "XPOLYNOM", "QED_TYPE_bfs", "TILTSURF"])
def test_build_and_switch_surface(name):
    kind, params = VARIANTS[name]
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    p["surfaces"][0].update(type=kind, params={f"par{k}": v for k, v in params.items()})
    if name == "TILTSURF":
        p["surfaces"][0]["radius"] = "inf"
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(p))
    assert np.isfinite(backend.operand("EFFL", 0, 2, []))
    assert backend.change_surface_type(1, "Standard") == "Standard"
    assert backend.change_surface_type(1, kind) == kind
