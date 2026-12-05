"""用 OpticStudio 保存的 sequential 变体逐条重放系统设置的真值。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, zmx
from rtc.operands import Operands
from rtc.system import OpticalSystem
from rtc.trace import trace

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "modes"
FINITE = sorted(p.stem for p in FIXTURES.glob("*.json") if p.name.startswith(("entrance_pupil_diameter-", "object_na-", "float_by_stop-")))
AIM_RESIDUAL = {"entrance_pupil_diameter-object_height-real", "object_na-angle-paraxial", "object_na-angle-real"}


def read(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", [*FINITE, "vignetting", "object_cone_angle", "working_f_number",
                                  *(p.stem for p in FIXTURES.glob("tele-*.json")), *(p.stem for p in FIXTURES.glob("mixed-*.json")),
                                  *(p.stem for p in FIXTURES.glob("*-radial-*.json")), *(p.stem for p in FIXTURES.glob("*-rectangular-*.json"))])
def test_finite_conjugate_rays(name):
    data = read(name)
    lens = zmx.parse_text(data["zmx"])
    for w, (um, _) in enumerate(lens.active_wavelengths, 1):
        system = OpticalSystem(lens, um, allow_unverified=bool(lens.ray_aiming))
        for surface, rows in data["rays"].items():
            expected = np.array(rows)
            expected = expected[expected[:, 0] == w]
            hx, hy, px, py = expected[:, 1:5].T
            block = trace(system, px, py, hx, hy)
            actual = np.column_stack([block.at(int(surface))[key] for key in "xyzlmn"])
            if int(surface) == block.surface_index[-1]:
                np.testing.assert_array_equal(block.error, expected[:, 5])
                np.testing.assert_array_equal(block.vig, expected[:, 6])
            actual = actual[expected[:, 5] == 0]
            expected = expected[expected[:, 5] == 0]
            limit = 1.04e-9 if name in AIM_RESIDUAL else 1e-9
            if lens.field_type == "OP3" and system.finite_object:
                limit = 5.89e-9
            np.testing.assert_allclose(actual[:, :3], expected[:, 7:10], atol=limit, rtol=0)
            np.testing.assert_allclose(actual[:, 3:], expected[:, 10:], atol=1e-9, rtol=0)
        np.testing.assert_allclose(2 * system.pupil_reference()[1], data["operands"]["EPDI"], rtol=1e-9, atol=0)

    if not lens.ray_aiming and lens.field_type in ("ANGLE", "OP1") and not lens.telecentric_object and lens.aperture_type in ("OBNA", "EPD", "FLOA"):
        op = Operands(system.primary_system())
        np.testing.assert_allclose((op.expp(), op.expd()), [data["operands"][key] for key in ("EXPP", "EXPD")], atol=0, rtol=1e-9)


@pytest.mark.parametrize("name", ["vignetting", "object_na-distance--30", "float_by_stop-distance-0", "tele-working_f_number", "tele-object_cone_angle",
                                  "object_cone_angle", "working_f_number", "paraxial_image_height-radial-85",
                                  "paraxial_image_height-radial-inf", "real_image_height-radial-85", "real_image_height-radial-inf"])
def test_off_table_launch_derivatives(name):
    lens = zmx.parse_text(read(name)["zmx"])
    system = OpticalSystem(lens, lens.active_wavelengths[0][0])
    var = adtrace.Variable(0, "curvature")
    value = var.value(system)
    px, py, hx, hy = [.31, -.6], [-.47, .72], [.5, .26], [0, .72]
    image = lens.surfaces[-1].index
    tangent = adtrace.trace_ad(system, px, py, [var], [value], hx, hy).at(image)
    step = 1e-7
    samples = [trace(adtrace.system_with_variables(system, [var], [value + sign * step]), px, py, hx, hy).at(image) for sign in (1, -1)]
    for key in "xyzlmn":
        np.testing.assert_allclose(tangent[key].d[0], (samples[0][key] - samples[1][key]) / (2 * step), rtol=2e-7, atol=1e-7)


def test_theodolite_prescription_edit_and_native_round_trip(tmp_path):
    from record_modes import settings
    from saos import prescription
    from saos.backend.rtc import RtcBackend

    p = settings("entrance_pupil_diameter", "theodolite_angle", "off")
    p["fields"].update(x=[0, -6, 20], y=[0, 10, 30])
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(p))
    backend.save_as(tmp_path / "mixed.zmx")
    model = backend.system_info()
    assert model["fields"]["items"][2]["y"] == pytest.approx(30.)
    saved = zmx.parse(tmp_path / "mixed.zmx")
    assert saved.fields[2][1] == pytest.approx(31.566703966140963)
    expected = np.asarray(read("mixed-rectangular")["rays"]["5"])
    result = backend.trace_batch(expected[:, :5], 5)
    np.testing.assert_allclose(result.y, expected[:, 8], atol=1e-9, rtol=0)
