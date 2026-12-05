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
from saos.protocol import ErrorCode, SaosError
from surface_truth import VARIANTS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces"
VERIFIED = ("ALTERNAT", "ALTERNAO", "ODDASPHE", "XASPHERE", "XOSPHERE", "XPOLYNOM", "XPOLYNOM_low", "TILTSURF",
            "QED_TYPE_bfs", "QED_TYPE_con", "QED_TYPE_bfs_high", "QED_TYPE_con_high",
            "QED_TYPE_bfs_base", "QED_TYPE_con_base", "SUPERCON", "IRREGULA", "CONJUGAT", "BICONICZ", "TOROIDAL",
            "TOROIDAL_negative", "FZERNSAG", "SZERNSAG", "AZERNSAG", "PARAX_XY", "CHEBYSHV", "CHEBYSHV_edge", "OFFAXISCF", "QFREEFORM", "QFREEFORM_mixed", "QFREEFORM_mixed3")
COLUMNS = ("x", "y", "z", "l", "m", "n")


def test_sparse_coefficient_variable_and_radius_pickup_survive_save(tmp_path):
    record = json.loads((FIXTURES / "XASPHERE.json").read_text(encoding="utf-8"))
    path = tmp_path / "surface.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    backend.set_solve(2, "radius", {"type": "pickup", "surface": 1, "scale": -1.0})
    backend.set_param("1.par254", 0.0)
    backend.save_as(tmp_path / "saved.zmx")
    loaded = RtcBackend(tmp_path / "saved.zmx", standalone=True)
    assert "1.par254" in loaded.variables()
    assert loaded.get_param("1.par254") == 0.0
    loaded.set_param("1.radius", 62.0)
    assert loaded.get_param("2.radius") == pytest.approx(-62.0)


@pytest.mark.parametrize("name", ("CONJUGAT", "ELLIGRAT", "VARLSGRT"))
def test_finite_height_paraxial_operands(name, tmp_path):
    record = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    path = tmp_path / "surface.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for surface, py, height, slope in record["paraxial"]:
        observed = [backend.operand(op, surface, 2, [0., 0., 0., py]) for op in ("PARY", "PATY")]
        np.testing.assert_allclose(observed, [height, slope], rtol=1e-9, atol=1e-12)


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
    ("CHEBYSHV", (3, 4, 13, 14, 19, 34)), ("PARAX_XY", (1, 2)),
    ("OFFAXISCF", (13, 15, 16, 18, 19, 24)), ("QFREEFORM", (1, 2, 4, 13, 14, 16)),
    ("QFREEFORM_mixed", tuple(range(13, 26))), ("QFREEFORM_mixed3", tuple(range(13, 21))),
    ("SUPERCON", (14, 15, 16, 17)), ("IRREGULA", (1, 2, 3, 4, 5, 6, 7, 8)), ("CONJUGAT", (1, 2, 3, 4, 5, 6)),
    ("FZERNSAG", (9, 10, 14, 15, 29, 51)), ("SZERNSAG", (9, 10, 14, 15, 29, 245)),
    ("AZERNSAG", (15, 16, 19, 21, 32)), ("BICONICZ", (1, 4, 14, 45, 56)), ("TOROIDAL", (1, 2, 14, 15, 26)),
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


@pytest.mark.parametrize("name", ["ALTERNAT", "ALTERNAO", "ODDASPHE", "XASPHERE", "XOSPHERE", "XPOLYNOM", "QED_TYPE_bfs", "TILTSURF", "IRREGULA", "SUPERCON",
                                  "CONJUGAT", "FZERNSAG", "SZERNSAG", "BICONICZ", "TOROIDAL", "AZERNSAG", "PARAX_XY", "BINARY_1", "BINARY_2",
                                  "DGRATING", "FRESNELS", "FZERNPHA", "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2", "RGRATING", "TOROGRAT", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "CHEBYSHV", "OFFAXISCF", "QFREEFORM"])
def test_build_and_switch_surface(name):
    kind, params = VARIANTS[name]
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    p["surfaces"][0].update(type=kind, params={f"par{k}": v for k, v in params.items()})
    if name == "IRREGULA":
        p["surfaces"][0]["semi_diameter"] = 5.0
    if name in ("TILTSURF", "PARAX_XY"):
        p["surfaces"][0]["radius"] = "inf"
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(p))
    assert np.isfinite(backend.operand("EFFL", 0, 2, []))
    assert backend.change_surface_type(1, "Standard") == "Standard"
    assert backend.change_surface_type(1, kind) == kind

@pytest.mark.parametrize("batch", (False, True))
def test_edit_refuses_out_of_range_freeform_without_changing_lens(batch, tmp_path):
    record = json.loads((FIXTURES / "QFREEFORM_mixed.json").read_text(encoding="utf-8"))
    path = tmp_path / "freeform.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    with pytest.raises(SaosError, match="maximum term|radial power") as failed:
        if batch:
            backend.apply_values({"1.par4": 3.75, "1.par3": 21})
        else:
            backend.set_param("1.par3", 21)
    assert failed.value.code == ErrorCode.BACKEND_UNSUPPORTED
    assert backend.get_param("1.par3") == 4
    assert backend.get_param("1.par4") == 4.9
    assert backend.operand("EFFL", 0, 2, []) == pytest.approx(record["effl"], rel=1e-9)


def test_polynomial_sag_and_refused_native_batch_trace(tmp_path):
    record = json.loads((FIXTURES / "POLYNOMI.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(record["zmx"])
    grid = np.array(record["grid"])
    actual = np.column_stack(geometry.make(lens.surface(1)).sag(*grid[:, :2].T))
    np.testing.assert_allclose(actual, grid[:, 2:], rtol=0, atol=1e-12)
    path = tmp_path / "polynomial.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    with pytest.raises(SaosError, match="POLYNOMI") as failed:
        RtcBackend(path, standalone=True)
    assert failed.value.code == ErrorCode.BACKEND_UNSUPPORTED

@pytest.mark.parametrize("name", ("FRESNELS", "FRESNELS_second"))
def test_fresnel_backend_reports_geometry_and_refuses_phase(name, tmp_path):
    record = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    path = tmp_path / "fresnel.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    assert backend.operand("EFFL", 0, 2, []) == pytest.approx(record["effl"], rel=1e-9)
    batch = backend.trace_batch(record["rays"], 4)
    actual = np.column_stack([getattr(batch, key) for key in COLUMNS])
    np.testing.assert_allclose(actual, np.array(record["trace"]["4"])[:, 2:], rtol=0, atol=1e-9)
    assert any("Fresnel" in reason for reason in backend.unverified())
    with pytest.raises(SaosError, match="Fresnel") as failed:
        backend.wavefront_rms(2, [1])
    assert failed.value.code == ErrorCode.BACKEND_UNSUPPORTED
