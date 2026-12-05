"""逐面电场和全瞳透过率回放，全部来自同一 ZOS-API 顺序镜头存盘。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.transmission import coda_value, system_transmission
from rtc.coating import CoatingFile
from rtc.material import GlassCatalog
from rtc.material.absorption import internal_transmission
from rtc.polarization import polarization_system, polarization_trace

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "polar"
VARIANTS = ("sequential", "iris", "reflective", "folded", "stack", "taper", "table", "ideal", "fold_stack", "offsets", "jones")


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", VARIANTS)
def test_polarized_rays(name):
    truth = fixture(name)
    lens = zmx.parse_text(truth["zmx"])
    catalog = CoatingFile.parse(truth["coating_text"] or "")
    for ray in truth["rays"]:
        system = polarization_system(lens, lens.active_wavelengths[ray["wave"] - 1][0])
        rays = polarization_trace(system, *ray["pupil"], *ray["normalized_field"], catalog=catalog)
        for k, surface in enumerate(ray["surfaces"]):
            values = dict(zip(truth["codes"], surface["coda"], strict=True))
            for code in range(-7, 9):
                assert coda_value(rays, k, code) == pytest.approx(values[code], rel=1e-9, abs=3e-14)
            field = [complex(values[c], values[c+1]) for c in (101, 103, 105)]
            np.testing.assert_allclose(rays.field[0, k], field, rtol=0., atol=3e-9)
            for code in (110, 111, 112, 113):
                delta = coda_value(rays, k, code) - values[code]
                assert abs((delta + np.pi) % (2*np.pi) - np.pi) < 4e-9
            for code in (121, 122):
                assert abs(coda_value(rays, k, code) - values[code]) < 4e-11
            assert abs((coda_value(rays, k, 123) - values[123] + 90) % 180 - 90) < 1e-9


@pytest.mark.parametrize("name", VARIANTS)
def test_ray_trace_analysis(name):
    truth = fixture(name)
    lens = zmx.parse_text(truth["zmx"])
    system = polarization_system(lens)
    rays = polarization_trace(system, 0., 1., catalog=CoatingFile.parse(truth["coating_text"] or ""))
    for row in truth["polarization_ray_trace"]["surfaces"]:
        k = row["surface"] - 1
        real, imag = np.asarray(row["field_xyz"])
        np.testing.assert_allclose(rays.field[0, k], real + 1j*imag, rtol=0., atol=3e-9)
        assert rays.intensity(k)[0] == pytest.approx(row["intensity"][0], rel=1e-9)


@pytest.mark.parametrize("name", VARIANTS)
def test_system_transmission(name):
    truth = fixture(name)
    lens = zmx.parse_text(truth["zmx"])
    catalog = CoatingFile.parse(truth["coating_text"] or "")
    sampling = truth["transmission"]["grid"][0]
    result = system_transmission(lens, sampling, catalog=catalog)
    expected = np.asarray(truth["transmission"]["field_major_wave_transmission"])[:, 1]
    np.testing.assert_allclose(result.ravel(), expected, rtol=0., atol=5.01e-10)
    if "transmission_grid" in truth:
        for f, w, value in truth["transmission_grid"]["field_wave_mean_coda"]:
            assert result[f - 1, w - 1] == pytest.approx(value, rel=1e-9, abs=0.)


@pytest.mark.parametrize(("glass_name", "key"), [("N-BK7", "bulk"), ("BAF50", "bulk_baf50")])
def test_catalog_absorption(glass_name, key):
    glass = GlassCatalog().get(glass_name, ["SCHOTT"])
    for wave, thickness, incoming, interface, exit_intensity in fixture("probes/normal_bulk")[key]:
        actual = internal_transmission(glass, wave, thickness)
        assert actual == pytest.approx(exit_intensity / (incoming * interface), rel=1e-9, abs=0.)


def test_mirror_layer_order_and_replication():
    data = fixture("probes/normal_bulk")
    catalog = CoatingFile.parse(data["coating_text"])
    for name, row in data["mirror"]:
        values = dict(zip(data["mirror_codes"], row))
        c = catalog.coefficients(name, .5876, .5876, 1., 1., 45., mirror=True)
        for a, j in ((c.rs, -6), (c.rp, 6), (c.ts, -4), (c.tp, 4)):
            assert a == pytest.approx(complex(values[j], values[j + int(np.sign(j))]), rel=1e-9, abs=1e-14)


def test_quoted_native_catalog_name():
    rows = fixture("probes/ellipse")["quoted_native_records"]
    assert zmx.parse_text("\n".join(rows)).coating_file == "SAOS WP7 QUOTED.DAT"


def test_near_normal_anisotropic_coating():
    from dataclasses import replace

    truth = fixture("probes/normal_bulk")
    lens = zmx.parse_text(fixture("sequential")["zmx"])
    first = lens.surface(1)
    first.curvature = 0.
    first.coating = truth["normal_coating"]
    catalog = CoatingFile.parse(truth["coating_text"])
    for jx, jy, phase, field_angle, expected in truth["normal"]:
        lens.fields = [(0., field_angle, 1.)]
        pol = replace(lens.polarization, jx=jx, jy=jy, y_phase=phase, unpolarized=False)
        rays = polarization_trace(polarization_system(lens), 0., 0., 0., 1., catalog=catalog, polarization=pol)
        values = [coda_value(rays, 0, code) for code in truth["codes"]]
        np.testing.assert_allclose(values, expected, rtol=1e-9, atol=1e-13)


def test_pupil_map_and_jones_pupil():
    from rtc.analysis.polarization_pupil import jones_pupil, pupil_map

    truth = fixture("stack")
    system = polarization_system(zmx.parse_text(truth["zmx"]))
    catalog = CoatingFile.parse(truth["coating_text"])
    raw = truth["pupil_map"]
    px, py, ex, ey, intensity, phase, angle = np.asarray(raw["rows"]).T
    pupil = pupil_map(system, px, py, catalog=catalog)
    for actual, expected in ((pupil.ex, ex), (pupil.ey, ey), (pupil.intensity, intensity)):
        np.testing.assert_allclose(actual, expected, rtol=0., atol=5.01e-10)
    np.testing.assert_allclose(pupil.phase_difference_deg, phase, rtol=0., atol=5.01e-7)
    np.testing.assert_allclose(pupil.orientation_deg, angle, rtol=0., atol=5.01e-8)
    jones = jones_pupil(system, px, py, catalog=catalog)
    measured = np.empty_like(jones.local_xyz)
    for jx, _, x, y, data in raw["basis"]:
        i = np.flatnonzero((px == x) & (py == y)).item()
        components = np.asarray(data).reshape(3, 2)
        measured[i, :, 0 if jx else 1] = components @ [1., 1j]
    np.testing.assert_allclose(jones.local_xyz, measured, rtol=0., atol=1e-9)
    for i, fields in enumerate(measured):
        normal = np.cross(*fields.T)
        k = (normal / normal[2]).real
        k /= np.linalg.norm(k)
        x = [1., 0., 0.] - k[0] * k
        x /= np.linalg.norm(x)
        matrix = np.stack((x, np.cross(k, x))) @ fields
        intensities, vectors = np.linalg.eigh(matrix.conj().T @ matrix)
        assert jones.diattenuation[i] == pytest.approx(np.diff(intensities).item() / sum(intensities), abs=1e-9)
        unitary = matrix @ (vectors / np.sqrt(intensities)) @ vectors.conj().T
        retardance = 2 * np.rad2deg(np.arccos(np.clip(abs(unitary.trace()) / 2, 0., 1.)))
        assert jones.retardance_deg[i] == pytest.approx(retardance, abs=1e-7)


def test_degenerate_coda_ellipse():
    from dataclasses import replace

    truth = fixture("probes/ellipse")
    lens = zmx.parse_text(fixture("sequential")["zmx"])
    lens.surface(1).coating = truth["coating"]
    catalog = CoatingFile.parse(fixture("ideal")["coating_text"])
    system = polarization_system(lens)
    for jx, jy, phase, expected in truth["rows"]:
        pol = replace(lens.polarization, jx=jx, jy=jy, x_phase=phase, y_phase=phase)
        rays = polarization_trace(system, 0., 0., catalog=catalog, polarization=pol)
        for code, value in zip(truth["codes"], expected, strict=True):
            actual = coda_value(rays, 0, code)
            if code == 110:
                assert abs((actual - value + np.pi) % (2*np.pi) - np.pi) < 1e-9
            elif code == 123:
                assert abs((actual - value + 90) % 180 - 90) < 1e-8
            else:
                assert actual == pytest.approx(value, rel=1e-9, abs=1e-12)


@pytest.mark.parametrize("coating", ["uncoated", "WPSPLIT"])
def test_registered_coating_operands(tmp_path, monkeypatch, coating):
    from saos.backend.rtc import RtcBackend

    native = fixture("offsets")
    probe = fixture("probes/constraints")
    text = "\n".join(native["zmx"].splitlines())
    if coating != "uncoated":
        text = text.replace("SURF 2\n", f"SURF 2\n  COAT {coating}\n")
    path = tmp_path / "lens.zmx"
    path.write_text(text, encoding="utf-8")
    (tmp_path / zmx.parse_text(text).coating_file).write_text(native["coating_text"], encoding="utf-8")
    monkeypatch.setenv("RTC_COATINGS", str(tmp_path))
    backend = RtcBackend(path, standalone=True, freeze_solves=True)
    saved = tmp_path / "saved.zmx"
    backend.save_as(saved)
    backend.load(saved)
    assert backend.lens.surface(2).coating == ("" if coating == "uncoated" else coating)
    probe_rows = probe["surface2_coating"][coating]
    for name, s, layer, value in probe_rows["direct"]:
        assert backend.operand(name, s, layer, []) == pytest.approx(value, abs=1e-14)
    rows = probe_rows["rows"]
    backend.merit_append([{"type": op, "params": [s, layer], "target": target} for op, s, layer, _, _, target, _ in rows])
    np.testing.assert_allclose([row["value"] for row in backend.merit_rows()], [r[-1] for r in rows], rtol=0., atol=2e-15)
    if coating == "uncoated":
        for s, w, field, values in probe["coda"]:
            for code, value in zip(probe["codes"], values, strict=True):
                assert backend.operand("CODA", s, w, [field, code, *probe["pupil"]]) == pytest.approx(value, abs=3e-9)
        inputs = fixture("probes/coda_inputs")
        s, w, field = inputs["surface_wave_field"]
        for code, value in zip(inputs["codes"], inputs["values"], strict=True):
            assert backend.operand("CODA", s, w, [field, code, *inputs["pupil"]]) == pytest.approx(value, abs=3e-9)
        for s, w, field, value in inputs["bounds"]:
            assert backend.operand("CODA", s, w, [field, 0, *inputs["pupil"]]) == pytest.approx(value, rel=1e-9)


def test_apodization_and_vignetting():
    truth = fixture("probes/illumination")["variants"]
    for name, data in truth.items():
        lens = zmx.parse_text(data["zmx"])
        if name in {"gaussian", "cosine_cubed"}:
            with pytest.raises(NotImplementedError, match="apodization"):
                system_transmission(lens)
        else:
            values = np.asarray(data["transmission"]["field_major_wave_transmission"])[:, 1]
            np.testing.assert_allclose(system_transmission(lens).ravel(), values, atol=5.01e-10, rtol=0.)


@pytest.mark.parametrize("mode", ["mixed", "non_sequential"])
def test_sequential_geometry_required(mode):
    case = FIXTURES.parents[1] / "cases" / f"{mode}.zmx"
    with pytest.raises(NotImplementedError, match="sequential geometry"):
        polarization_system(zmx.parse(case))


def test_weak_field_phases():
    from dataclasses import replace

    truth = fixture("probes/phases")
    lens = zmx.parse_text(fixture("sequential")["zmx"])
    lens.surface(1).coating = "WPSPLIT"
    system = polarization_system(lens)
    catalog = CoatingFile.parse(fixture("ideal")["coating_text"])
    for jx, jy, xp, yp, values in truth["rows"]:
        state = replace(lens.polarization, jx=jx, jy=jy, x_phase=xp, y_phase=yp)
        rays = polarization_trace(system, 0., 0., catalog=catalog, polarization=state)
        np.testing.assert_allclose([coda_value(rays, 0, n) for n in truth["codes"]], values, rtol=1e-9, atol=1e-11)
    for jy, phase, values in truth["z_rows"]:
        state = replace(lens.polarization, jx=1., jy=jy, x_phase=0., y_phase=phase)
        rays = polarization_trace(system, 0., 0., 0., 1., catalog=catalog, polarization=state)
        np.testing.assert_allclose([coda_value(rays, 0, n) for n in truth["z_codes"]], values, rtol=1e-9, atol=1e-11)
