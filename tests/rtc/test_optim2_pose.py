"""重放 OpticStudio 折叠镜头的原生坐标断点求解和 CODE V 终点的向导评价。"""

import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "optim2"
TRUTH = json.loads((FIXTURES / "posed-solves.json").read_bytes())


def _native_case(name, path):
    case = TRUTH["cases"][name]
    index = case["index"]
    marker, end = (f"\nSURF {i}\n" for i in (index, index + 1))
    before, rest = TRUTH["bases"][case["family"]].split(marker, 1)
    text = before + marker + case["surface"] + end + rest.split(end, 1)[1]
    path.write_text(text, encoding="utf-16")
    return case


@pytest.mark.parametrize("name", TRUTH["cases"])
def test_coordinate_break_solve_after_upstream_edits(name, tmp_path):
    path = tmp_path / "solved.zmx"
    case = _native_case(name, path)
    index = case["index"]
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        for upstream, *expected in case["states"]:
            backend.set_param("2.par3", upstream)
            actual = [backend.get_param(f"{index}.par{i}") for i in range(1, 5)]
            np.testing.assert_allclose(actual, expected, atol=1e-10, rtol=1e-10)
        backend.save_as(path)
        backend.load(path)
        upstream, *expected = case["states"][0]
        backend.set_param("2.par3", upstream)
        actual = [backend.get_param(f"{index}.par{i}") for i in range(1, 5)]
        np.testing.assert_allclose(actual, expected, atol=1e-10, rtol=1e-10)
    finally:
        backend.close()


@pytest.mark.parametrize("name", ["fold/order0/1234", "refracted/order1/1234"])
def test_implicit_chief_ray_derivatives(name, tmp_path):
    from rtc.adtrace import Variable
    from rtc.solves import chief_ray_parameter_derivatives

    path = tmp_path / "solved.zmx"
    case = _native_case(name, path)
    index = case["index"]
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        system = backend.optical_system(backend.lens.primary_wave)
        variables = [Variable(1, "param", 3), Variable(0, "thickness")]
        derived = chief_ray_parameter_derivatives(system, index, variables)
        exact = np.array([derived[f"par{i}"] for i in range(1, 5)])

        def values(key, value):
            backend.set_param(key, value)
            return np.array([backend.get_param(f"{index}.par{i}") for i in range(1, 5)])

        for j, key in enumerate(("2.par3", "1.thickness")):
            x = backend.get_param(key)
            h = .01
            coarse = (values(key, x + h) - values(key, x - h)) / (2*h)
            fine = (values(key, x + h/2) - values(key, x - h/2)) / h
            values(key, x)
            richardson = (4*fine - coarse) / 3
            np.testing.assert_allclose(exact[:, j], richardson, atol=1e-9, rtol=1e-6)
    finally:
        backend.close()


def test_set_chief_ray_parameter_solve(tmp_path):
    case = TRUTH["cases"]["fold/order0/3"]
    path = tmp_path / "base.zmx"
    path.write_text(TRUTH["bases"]["fold"], encoding="utf-16")
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        for i, value in enumerate((.3, -.16, 45, 2.4, -1.25), 1):
            backend.set_param(f"4.par{i}", value)
        backend.set_solve(4, "par3", {"type": "pickup_chief_ray", "field": 2, "wave": 1})
        for upstream, _, _, tilt_x, _ in case["states"]:
            backend.set_param("2.par3", upstream)
            assert backend.get_param("4.par3") == pytest.approx(tilt_x, abs=1e-10)
    finally:
        backend.close()


@pytest.mark.parametrize("case", ["sequential", "reflective", "iris", "folded", "sequential_full", "sequential_full_solve", "reflective_full", "iris_full", "folded_full"])
def test_codev_endpoint_matches_opticstudio_wizard(case, tmp_path):
    start = json.loads((FIXTURES / f"{case}.json").read_bytes())
    endpoint = json.loads((FIXTURES / f"codev-{case}.json").read_bytes())
    path = tmp_path / "endpoint.zmx"
    path.write_text(start["start"]["zmx"], encoding="utf-16")
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(path)
        for key, value in zip(endpoint["variables"], endpoint["final_values"], strict=True):
            backend.set_param(key, value)
        assert backend.merit_value() == pytest.approx(endpoint["opticstudio_wizard_endpoint_mm"], abs=1e-12, rel=1e-9)
    finally:
        backend.close()
