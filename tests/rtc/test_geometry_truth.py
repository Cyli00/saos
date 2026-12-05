"""逐面回放 OpticStudio 录制的倾斜、偏心和折叠系统。"""

import json

import numpy as np
import pytest

from case_variants import CASES, GEOMETRY, base
from rtc import psf
from rtc.trace import trace
from saos import prescription
from saos.backend.rtc import RtcBackend

FIXTURES = CASES.parent / "rtc" / "geometry"
LOCAL = ("REAX", "REAY", "REAZ", "REAA", "REAB", "REAC")
GLOBAL = ("RAGX", "RAGY", "RAGZ", "RAGA", "RAGB", "RAGC")
RAY_TOL = 1e-9


@pytest.fixture(scope="module", params=[v.name for v in GEOMETRY])
def recorded(request, tmp_path_factory):
    path = FIXTURES / (request.param + ".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if "zmx" in data:
        lens = tmp_path_factory.mktemp("geometry") / (path.stem + ".zmx")
        lens.write_text(data["zmx"], encoding="utf-16", newline="")
    else:
        lens = CASES / "folded.zmx"
    backend = RtcBackend(lens, standalone=True)
    try:
        yield data, backend
    finally:
        backend.close()


def test_surface_poses_match_opticstudio(recorded):
    data, backend = recorded
    for surface in data["surfaces"]:
        index = surface["index"]
        recorded_rotation, recorded_offset = surface["pose"]
        rotation, offset = backend.global_matrix(index)
        np.testing.assert_allclose(rotation, np.reshape(recorded_rotation, (3, 3)), rtol=0, atol=RAY_TOL, err_msg=f"S{index} rotation")
        np.testing.assert_allclose(offset, recorded_offset, rtol=0, atol=RAY_TOL, err_msg=f"S{index} offset")
        for name, expected in surface["glc"].items():
            if name == "GLCR":
                actual = [backend.operand(name, index, element, []) for element in range(1, 10)]
            else:
                actual = backend.operand(name, index, 0, [])
            np.testing.assert_allclose(actual, expected, rtol=0, atol=RAY_TOL, err_msg=f"S{index} {name}")


def _aim_residual(variant, ray):
    wave, hx, hy, px, py = ray
    if not variant.startswith(("iris_tilted_stop_paraxial", "iris_tilted_stop_real")):
        return False
    if variant.endswith("_uncached"):
        return (hx, hy) == (0, 1) and (px, py) in ((-0.95, 0), (-0.6, -0.6))
    return (((hx, hy) == (0, 0) and (px, py) in ((-0.25, 0.45), (0.95, 0)))
            or (wave, hx, hy, px, py) == (1, 0.6, 0.8, 0.1, -0.1))


def test_batch_local_rays_match_opticstudio(recorded):
    data, backend = recorded
    known = np.array([_aim_residual(data["variant"], ray) for ray in data["rays"]])
    for surface in data["surfaces"]:
        index = surface["index"]
        rays = backend.trace_batch(data["rays"], index)
        expected = np.asarray(surface["local"], dtype=float)
        np.testing.assert_array_equal(rays.error, expected[:, 0], err_msg=f"S{index} ray errors")
        np.testing.assert_array_equal(rays.vignette, expected[:, 1], err_msg=f"S{index} vignetting")
        traced = expected[:, 0] == 0
        actual = np.column_stack((rays.x, rays.y, rays.z, rays.l, rays.m, rays.n))
        np.testing.assert_allclose(actual[traced, 3:], expected[traced, 5:], rtol=0, atol=RAY_TOL, err_msg=f"S{index} direction")
        for selected, limit in ((traced & ~known, RAY_TOL), (traced & known, 3.1e-8)):
            np.testing.assert_allclose(actual[selected, :3], expected[selected, 2:5], rtol=0, atol=limit, err_msg=f"S{index} position")


def test_local_and_global_ray_operands_match_opticstudio(recorded):
    data, backend = recorded
    for surface in data["surfaces"]:
        index = surface["index"]
        specs, expected, tolerances = [], [], []
        for ray, local, world in zip(data["rays"], surface["local"], surface["global"], strict=True):
            if local[0]:
                continue
            for names, values in ((LOCAL, local[2:]), (GLOBAL, world)):
                for column, (name, value) in enumerate(zip(names, values, strict=True)):
                    specs.append({"type": name, "params": [index, *ray]})
                    expected.append(value)
                    tolerances.append(3.1e-8 if column < 3 and _aim_residual(data["variant"], ray) else RAY_TOL)
        backend.merit_clear()
        backend.merit_add(specs)
        actual = [row["value"] for row in backend.merit_rows()]
        errors = np.abs(np.asarray(actual) - expected)
        failed = np.flatnonzero(errors > tolerances)
        assert np.isfinite(errors).all()
        assert failed.size == 0, [(specs[k], errors[k]) for k in failed[:3]]


@pytest.mark.parametrize("recorded", [
    pytest.param(v.name, marks=pytest.mark.xfail(strict=True, reason="倾斜光阑瞄准的逐光线迭代残差超出 1e-9 mm"))
    for v in GEOMETRY if v.name.startswith(("iris_tilted_stop_paraxial", "iris_tilted_stop_real"))
], indirect=True)
def test_aimed_intercepts_meet_the_strict_position_target(recorded):
    data, backend = recorded
    known = np.array([_aim_residual(data["variant"], ray) for ray in data["rays"]])
    assert known.any()
    for surface in data["surfaces"]:
        index = surface["index"]
        result = backend.trace_batch(data["rays"], index)
        actual = np.column_stack((result.x, result.y, result.z))
        expected = np.asarray(surface["local"])[:, 2:5]
        np.testing.assert_allclose(actual[known], expected[known], rtol=0, atol=RAY_TOL, err_msg=f"S{index}")


def test_paraxial_data_match_opticstudio(recorded):
    data, backend = recorded
    for wave, values in data["first_order"].items():
        for name in ("EFFL", "EPDI", "ENPP"):
            expected = values[name]
            actual = backend.operand(name, 0, int(wave), [])
            assert actual == pytest.approx(expected, rel=1e-9, abs=0 if expected else 1e-12), (wave, name)
    wave, *coords = data["paraxial_ray"]
    for surface in data["surfaces"]:
        for name, expected in surface["paraxial"].items():
            index = surface["index"]
            actual = backend.operand(name, index, wave, coords)
            assert actual == pytest.approx(expected, rel=1e-9, abs=0 if expected else 1e-12), (index, name)


def test_opd_in_waves_matches_opticstudio(recorded):
    data, backend = recorded
    rows = np.asarray(data["opd"])
    for wave, hx, hy in np.unique(rows[:, :3], axis=0):
        sample = rows[(rows[:, 0] == wave) & (rows[:, 1] == hx) & (rows[:, 2] == hy)]
        system = backend.optical_system(int(wave))
        length, valid = psf.opd_rays(system, sample[:, 3], sample[:, 4], hx, hy)
        image = data["surfaces"][-1]
        states = {tuple(ray): local[:2] for ray, local in zip(data["rays"], image["local"], strict=True)}
        expected_valid = [states[tuple(row[:5])] == [0, 0] for row in sample]
        np.testing.assert_array_equal(valid, expected_valid)
        if not np.all(valid):
            assert np.isnan(length[~valid]).all()
            block = trace(system, np.r_[0.0, sample[:, 3]], np.r_[0.0, sample[:, 4]], hx, hy)
            paths, reaches_image = psf.opd_from_trace(system, block, hx=hx, hy=hy, include_vignetted=True)
            assert reaches_image.all()
            np.testing.assert_allclose(paths[1:][valid], length[valid], rtol=0, atol=1e-12)
            length = paths[1:]
        waves = length / (system.wavelength * 1e-3)
        backend.merit_clear()
        backend.merit_add([{"type": "OPDC", "params": [0, *row[:5]]} for row in sample])
        np.testing.assert_allclose([r["value"] for r in backend.merit_rows()], sample[:, 5], rtol=0, atol=1e-6)
        for column, name in ((5, "OPDC"), (6, "OPDX")):
            np.testing.assert_allclose(waves, sample[:, column], rtol=0, atol=1e-6, err_msg=f"{name} wave {wave}, H=({hx}, {hy})")


EXPP_RESIDUAL = {
    "sequential_break_0", "sequential_break_1", "sequential_break_consider", "sequential_explicit",
    "iris_break_before_stop_consider", "iris_break_before_stop_epd",
}


@pytest.mark.parametrize("recorded", [
    pytest.param(v.name, marks=pytest.mark.xfail(strict=True, reason="三轴偏心出瞳局部 z 的近轴附近光线残差超出 1e-9 相对误差"))
    if v.name in EXPP_RESIDUAL else v.name for v in GEOMETRY
], indirect=True)
def test_exit_pupil_meets_the_strict_relative_target(recorded):
    data, backend = recorded
    for wave, values in data["first_order"].items():
        assert backend.operand("EXPP", 0, int(wave), []) == pytest.approx(values["EXPP"], rel=1e-9, abs=0)


def test_expp_and_aiming_report_measured_uncertainty(recorded):
    data, backend = recorded
    for wave, values in data["first_order"].items():
        assert abs(backend.operand("EXPP", 0, int(wave), []) - values["EXPP"]) < 2e-6
    provenance = backend.provenance()
    assert "EXPP" in provenance["operands_unverified"]
    if any(_aim_residual(data["variant"], ray) for ray in data["rays"]):
        assert any("tilted/decentred ray aiming" in item for item in provenance["unverified"])


def test_local_semi_diameters_and_layout_vertices(recorded):
    data, backend = recorded
    scene = backend.viz_data(None, full=False, fan=3)
    model = backend.describe_model(None)
    assert scene["system"]["non_axial"]
    for measured, drawn in zip(data["surfaces"], scene["surfaces"], strict=True):
        index = measured["index"]
        limit = 2e-8 if data["variant"] in {"iris_tilted_stop_real", "iris_tilted_stop_paraxial"} else RAY_TOL
        assert drawn["semi_diameter"] == pytest.approx(measured["semi_diameter"], rel=0, abs=limit), index
        shift = measured["pose"][1]
        np.testing.assert_allclose(model["surfaces"][index]["global_vertex"], shift, atol=RAY_TOL, rtol=0)
        if measured["semi_diameter"]:
            np.testing.assert_allclose(drawn["vertex"], shift, atol=RAY_TOL, rtol=0)
    primary = scene["system"]["primary_wave"]
    for ray in scene["layout"]["rays"]:
        if ray["px"] or ray["py"]:
            continue
        field = scene["system"]["normalized_fields"][ray["field"]]
        sample = [primary, *field, 0, 0]
        if sample in data["rays"]:
            k = data["rays"].index(sample)
            expected = [surface["global"][k][:3] for surface in data["surfaces"][:len(ray["points"])]]
            np.testing.assert_allclose(ray["points"], expected, atol=RAY_TOL, rtol=0)


def test_tilted_cement_face_crosses_the_front_face_only_after_rotation():
    raw = base("sequential")
    raw["surfaces"][0]["thickness"] = 1.0
    raw["surfaces"][2].pop("solves")
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(raw))
    assert not backend.interference()["crossings"]
    raw["surfaces"][1]["decenter_tilt"] = {"before": {"tilt_x": 15}, "after": "reverse"}
    backend.build(prescription.normalize(raw))
    assert [item["surfaces"] for item in backend.interference()["crossings"]] == [[1, 2]]
