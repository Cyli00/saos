import json
from pathlib import Path

import numpy as np
import pytest

from rtc_accuracy import assert_reconciled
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
                                  *(p.stem for p in FIXTURES.glob("*-radial-[0-9i]*.json")), *(p.stem for p in FIXTURES.glob("*-rectangular-[0-9i]*.json"))])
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

    assert system.primary_system().entrance_pupil()[0] == pytest.approx(data["operands"]["ENPP"], rel=1e-9, abs=1e-9)
    op = Operands(system.primary_system())
    assert op.expp() == pytest.approx(data["operands"]["EXPP"], rel=1e-9, abs=0.)
    assert op.expd() == pytest.approx(data["operands"]["EXPD"], rel=1e-9, abs=0.)


@pytest.mark.parametrize("name", ["cosine-cone", "entrance_pupil_diameter-angle-real", "object_na-object_height-real", "object_na-angle-paraxial",
                                  "vignetting", "object_na-distance--30", "float_by_stop-distance-0", "tele-working_f_number", "tele-object_cone_angle",
                                  "object_cone_angle", "working_f_number", "paraxial_image_height-radial-85",
                                  "paraxial_image_height-radial-inf", "real_image_height-radial-85", "real_image_height-radial-inf"])
def test_off_table_launch_derivatives(name):
    lens = zmx.parse_text(read(name)["zmx"])
    system = OpticalSystem(lens, lens.active_wavelengths[0][0], allow_unverified=bool(lens.ray_aiming))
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


@pytest.mark.parametrize("name", ["uniform", "gaussian", "cosine_cubed", "cosine-cone", "cosinf-uniform", "cosinf-cosine_cubed"])
def test_pupil_power_and_geometric_sampling(name, tmp_path):
    from rtc.analysis.energy import geometric_encircled_energy, geometric_mtf_curve
    from rtc.analysis.spot import standard_spot
    from saos.backend.rtc import RtcBackend

    data = read(name)
    path = tmp_path / "photometry.zmx"
    path.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(path, standalone=True)
    truth = data["photometry"]
    if np.isfinite(backend.lens.surface(0).thickness):
        assert backend.unreconciled({"GENC", "GENF"}) == ["GENC", "GENF"]
    if "operands" in data and "EXPD" in data["operands"]:
        assert backend.operand("EXPD", 0, 0, []) == pytest.approx(data["operands"]["EXPD"], rel=1e-9, abs=0.)
        assert "EXPD" not in backend.unreconciled(["EXPD"])
    rows = np.asarray(truth["batch"])
    np.testing.assert_allclose(backend.trace_batch(rows[:, :5], 5).intensity, rows[:, 5], atol=2e-15, rtol=0)
    for op, surf, args in (("RSCE", 3, [0, 1]), ("CENY", 5, [3, 0, 10]), ("GMTA", 1, [3, .15, 1, 1])):
        assert backend.operand(op, surf, 2, args) == pytest.approx(truth["operands"][op], rel=1e-6, abs=1e-14)
    spots = standard_spot(backend.lens, wave=2, density=7, reference="centroid", pattern="square")
    np.testing.assert_allclose([spot.rms * 1000 for spot in spots], truth["spot_rms_um"], rtol=1e-6, atol=1e-10)
    axis, curves = geometric_encircled_energy(backend.lens, field=3, wave=2, sample_size=32, max_radius_um=4000, diffraction_limit=False)
    energy = truth["GeometricEncircledEnergy"]
    np.testing.assert_allclose(np.interp(energy["x"], axis, curves[3]), energy["y"]["Fraction"], rtol=1e-6, atol=1e-15)
    axis, curves = geometric_mtf_curve(backend.lens, field=3, wave=2, sample_size=32, max_frequency=5, diffraction_limit=False)
    mtf = truth["GeometricMtf"]
    for curve, direction in zip(curves[3], ("Sagittal", "Tangential"), strict=True):
        np.testing.assert_allclose(np.interp(mtf["x"], axis, curve), mtf["y"][direction], rtol=1e-6, atol=1e-15)


@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("pupil-*.json")))
def test_cached_and_shifted_coaxial_exit_pupils(name):
    truth = read(name)
    lens = zmx.parse_text(truth["zmx"])
    op = Operands(OpticalSystem(lens, allow_unverified=True))
    np.testing.assert_allclose([op.expp(), op.expd()], [truth["operands"][k] for k in ("EXPP", "EXPD")], rtol=1e-9, atol=0)


@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("afocal-*.json")))
def test_afocal_fans_spot_and_angular_frequency(name, tmp_path):
    from rtc import psf
    from rtc.analysis.fans import ray_fans
    from rtc.analysis.spot import standard_spot

    from saos.backend.rtc import RtcBackend

    data = read(name)
    lens = zmx.parse_text(data["zmx"])
    truth = data["afocal"]
    for kind, key in (("transverse", "RayFan"), ("opd", "OpticalPathFan")):
        fans = ray_fans(lens, kind, field=3, wave=2, rays=4)
        np.testing.assert_allclose([f.values for f in fans], truth["fans"][key], atol=1e-7, rtol=1e-9)
    spot, = standard_spot(lens, field=3, wave=2, density=3)
    np.testing.assert_allclose([spot.rms, spot.geo], truth["spot"], atol=0., rtol=1e-9)
    system = OpticalSystem(lens, lens.active_wavelengths[1][0])
    _, _, step = psf.otf_fft(system, 0, 1, n=32)
    assert 31*step == pytest.approx(data["operands"]["EXPD"] / (.001*system.wavelength) * zmx.RADIANS_PER_UNIT[lens.afocal_unit], rel=1e-9)
    file = tmp_path / "afocal.zmx"
    file.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(file, standalone=True)
    result = backend.analysis("FftMtf", {"Field": 3, "Wavelength": 2, "SampleSize": "S_32x32"}, tmp_path / "mtf.txt")
    curve, = result["series"]
    assert curve["x_label"] == f"Angular Frequency in cycles per {lens.afocal_unit}"
    np.testing.assert_allclose(curve["x"][::30], truth["mtf"]["x"], rtol=1e-12)
    for axis, expected in truth["mtf"]["y"].items():
        np.testing.assert_allclose(curve["y"][axis][::30], expected, rtol=1e-6, atol=1e-10)


@pytest.mark.parametrize("unit", ["radians", "degrees", "arcminutes"])
def test_afocal_geometric_energy_and_mtf(unit):
    from rtc.analysis.energy import geometric_encircled_energy, geometric_mtf_curve

    data = read(f"afocal-{unit}")
    lens = zmx.parse_text(data["zmx"])
    geometry = data["afocal"]["geometry"]
    for compute, kind, columns in [(geometric_encircled_energy, "GeometricEncircledEnergy", ["Fraction"]),
                                   (geometric_mtf_curve, "GeometricMtf", ["Sagittal", "Tangential"])]:
        axis, values = compute(lens, field=3, wave=2, sample_size=32, diffraction_limit=False)
        np.testing.assert_allclose(axis, geometry[kind]["x"], rtol=1e-12)
        np.testing.assert_allclose(np.atleast_2d(values[3]), [geometry[kind]["y"][k] for k in columns], atol=1e-12, rtol=0.)

@pytest.mark.parametrize("name", ["vignetting", "mixed-radial", "mixed-rectangular"])
def test_automatic_semi_diameters_for_decentred_pupils_and_fields(name):
    from saos.backend.rtc_lens import auto_semi_diameters

    lens = zmx.parse_text(read(name)["zmx"])
    systems = [OpticalSystem(lens, um) for um, _ in lens.active_wavelengths]
    sizes = auto_semi_diameters(systems[lens.primary_wave-1], lens, len(systems),
                                lambda w, hx, hy, px, py: trace(systems[w-1], px, py, hx, hy))
    for surface in lens.surfaces[1:]:
        assert sizes[surface.index] == pytest.approx(surface.semi_diameter, rel=0, abs=1e-9)


@pytest.mark.parametrize("name", sorted(p.stem for pattern in ("direct-*.json", "vignette-*.json") for p in FIXTURES.glob(pattern)))
def test_reconciled_stop_and_field_launches_through_the_backend(name, tmp_path):
    from saos.backend.rtc import RtcBackend

    data = read(name)
    path = tmp_path / "direct.zmx"
    path.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(path, standalone=True)
    assert not any("aiming" in note or "finite object" in note for note in backend.unverified())
    for op, reference in data.get("operands", {}).items():
        assert backend.operand(op, 0, 2, []) == pytest.approx(reference, rel=1e-9, abs=1e-12)
    for surf, rows in data["rays"].items():
        expected = np.asarray(rows)
        rays = backend.trace_batch(expected[:, :5], int(surf))
        np.testing.assert_array_equal(rays.error, expected[:, 5])
        np.testing.assert_array_equal(rays.vignette, expected[:, 6])
        np.testing.assert_allclose(np.column_stack([getattr(rays, k) for k in "xyzlmn"]), expected[:, 7:], atol=1e-9, rtol=0)


@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("calibration-*.json")))
def test_float_by_stop_uses_paraxial_calibration_even_with_large_spherical_aberration(name):
    data = read(name)
    system = OpticalSystem(zmx.parse_text(data["zmx"]))
    ep, radius = system.pupil_reference()
    np.testing.assert_allclose([ep, 2*radius], [data["operands"][op] for op in ("ENPP", "EPDI")], rtol=1e-9, atol=1e-9)
    for surface, rows in data["rays"].items():
        expected = np.asarray(rows)
        hits = trace(system, expected[:, 3], expected[:, 4]).at(int(surface))
        ok = expected[:, 5] == 0
        np.testing.assert_allclose(np.column_stack([hits[k] for k in "xyzlmn"])[ok], expected[ok, 7:], atol=1e-9, rtol=0)


@pytest.mark.parametrize("options,raim,enhanced", [({"robust": True}, "1", "0"), ({"enhanced": True}, "0", "1"),
                                                  ({"robust": True, "enhanced": True}, "1", "0")])
def test_aiming_options_preserve_vendor_settings_and_report_unreconciled_rays(tmp_path, options, raim, enhanced):
    from record_modes import settings
    from saos import prescription
    from saos.backend.rtc import RtcBackend

    p = settings("entrance_pupil_diameter", "angle", "real")
    p["ray_aiming_options"] = {**options, "pupil_shift": [.15, -.22, .8], "pupil_compress": [.05, .13]}
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(p))
    file = tmp_path / "aim.zmx"
    backend.save_as(file)
    lines = {s.split()[0]: s.split()[1:] for s in zmx.decode_zmx_bytes(file.read_bytes()).splitlines() if s.strip()}
    assert lines["RAIM"][5] == raim
    assert lines.get("EERA", ["0"])[0] == enhanced
    np.testing.assert_array_equal(np.array(lines["PUSH"], float), [.8, -.22, .15, 0, .05, .13])
    loaded = RtcBackend(file, standalone=True)
    assert any("robust or enhanced" in path for path in loaded.unverified())
    assert any("compression" in path for path in loaded.unverified())


@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("opd-*.json")))
def test_optical_path_across_object_conjugates(name, tmp_path):
    from rtc.analysis.fans import ray_fans
    from saos.backend.rtc import RtcBackend

    data = read(name)
    path = tmp_path / "carrier.zmx"
    path.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(path, standalone=True)
    backend.merit_clear()
    rows = np.asarray(data["opdc"])
    backend.merit_add([{"type": "OPDC", "int2": int(w), "data": [hx, hy, px, py], "weight": 1}
                       for w, hx, hy, px, py, _ in rows])
    values = [r["value"] for r in backend.merit_rows()]
    valid = np.asarray(data["valid"])
    np.testing.assert_array_equal([v is not None for v in values], valid)
    np.testing.assert_allclose(np.asarray(values, float)[valid], rows[valid, 5], rtol=0, atol=1e-6)
    for wave, truth in data["fan"].items():
        fans = ray_fans(backend.lens, "opd", field=3, wave=int(wave), rays=5)
        if int(wave):
            np.testing.assert_allclose([f.values for f in fans], truth, rtol=0, atol=1e-6)
        else:
            for fan in fans:
                wavelength = backend.lens.active_wavelengths[fan.wave - 1][0]
                expected = truth[0 if fan.direction == "tangential" else 1][f"{wavelength:.6f}"]
                np.testing.assert_allclose(fan.values, expected, rtol=0, atol=1e-6)


def test_editing_an_admitted_aimed_field_keeps_the_last_valid_lens(tmp_path):
    from saos.backend.rtc import RtcBackend
    from saos.protocol import ErrorCode, SaosError

    file = tmp_path / "aim.zmx"
    file.write_text(read("direct-OP2-85-real")["zmx"], encoding="utf8")
    backend = RtcBackend(file, standalone=True)
    rows = [(2, .4, .7, -.2, .3)]
    image = backend.lens.surfaces[-1].index
    before = backend.trace_batch(rows, image)
    with pytest.raises(SaosError) as error:
        backend.set_param("1.curvature", .1)
    assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED
    np.testing.assert_array_equal(backend.trace_batch(rows, image).x, before.x)


@pytest.mark.parametrize("name", sorted(AIM_RESIDUAL | {"real_image_height-radial-85", "real_image_height-rectangular-85"}))
def test_finite_rays_meet_the_program_coordinate_accuracy(name):
    data = read(name)
    lens = zmx.parse_text(data["zmx"])
    image = lens.surfaces[-1].index
    rows = np.asarray(data["rays"][str(image)])
    for wave, (um, _) in enumerate(lens.active_wavelengths, 1):
        rays = rows[(rows[:, 0] == wave) & (rows[:, 5] == 0)]
        system = OpticalSystem(lens, um, allow_unverified=True)
        hit = trace(system, rays[:, 3], rays[:, 4], rays[:, 1], rays[:, 2]).at(image)
        assert_reconciled("mm", np.column_stack([hit[k] for k in "xyz"]), rays[:, 7:10])
        assert_reconciled("direction_cosine", np.column_stack([hit[k] for k in "lmn"]), rays[:, 10:13])


@pytest.mark.parametrize("name", sorted(p.stem for p in FIXTURES.glob("ray-units-*.json")))
def test_afocal_ray_and_rms_merit_units(name, tmp_path):
    from saos.backend.rtc import RtcBackend

    data = read(name)
    native = tmp_path / "units.zmx"
    native.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(native, standalone=True)
    backend.merit_clear()
    rows, expected = [], []
    for w, hx, hy, px, py, *values in data["operands"]:
        rows.extend({"type": op, "params": [0, w, hx, hy, px, py], "weight": 1} for op in data["columns"])
        expected.extend(values)
    backend.merit_add(rows)
    np.testing.assert_allclose([r["value"] for r in backend.merit_rows()], expected, rtol=0, atol=1e-9)
    for w, hx, hy, *values in data["rms4"]:
        result = [backend.operand(op, 3, w, [hx, hy]) for op in data["rms4_columns"]]
        np.testing.assert_allclose(result, values, rtol=1e-6, atol=1e-14)
