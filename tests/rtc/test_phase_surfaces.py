"""对照 OpticStudio 顺序衍射面与 Fresnel 面的入射位置、偏转、光程和焦距。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, firstorder, geometry, psf, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend.rtc import RtcBackend

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces"
PHASE_TYPES = ("RGRATING", "RGRATING_tangent", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "TOROGRAT", "DGRATING", "BINARY_1", "BINARY_1_abs", "BINARY_2", "FZERNPHA", "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2", "PARAX_XY")


def _read(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("state", ["edited", "saved"])
def test_binary2_zero_term_input_and_opticstudio_resave(state, tmp_path):
    record = _read("BINARY_2_dormant")
    path = tmp_path / f"{state}.zmx"
    path.write_text(record[state+"_zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for operand, expected in record[state]["firstorder"].items():
        assert backend.operand(operand, 0, 2, []) == pytest.approx(expected, rel=0, abs=1e-9)
    for surface, expected in record[state]["trace"].items():
        batch = backend.trace_batch(record["rays"], int(surface))
        np.testing.assert_array_equal(np.column_stack((batch.error, batch.vignette)), np.asarray(expected)[:, :2])
        actual = np.column_stack((batch.x, batch.y, batch.z, batch.l, batch.m, batch.n))
        np.testing.assert_allclose(actual, np.asarray(expected)[:, 2:], atol=1e-9, rtol=0)


@pytest.mark.parametrize("name", (*PHASE_TYPES, "FRESNELS", "FRESNELS_second"))
def test_sequential_phase_surface_against_opticstudio(name):
    record = _read(name)
    lens = zmx.parse_text(record["zmx"])
    primary = OpticalSystem(lens)
    grid = np.array(record["grid"])
    shape = geometry.make(lens.surface(record.get("surface", 1)))
    np.testing.assert_allclose(np.stack(shape.sag(*grid[:, :2].T), axis=1), grid[:, 2:], rtol=0, atol=1e-10)
    assert firstorder.effl(primary) == pytest.approx(record["effl"], rel=1e-9)
    if name.startswith("FRESNELS"):
        with pytest.raises(NotImplementedError, match="Fresnel"):
            psf.psf_fft(primary, n=8)
    rays = np.array(record["rays"])
    for wave, (um, _) in enumerate(lens.active_wavelengths, 1):
        system = OpticalSystem(lens, wavelength_um=um)
        indices = np.flatnonzero(rays[:, 0] == wave)
        wave_rays = rays[indices]
        for (hx, hy) in np.unique(wave_rays[:, 1:3], axis=0):
            mask = (wave_rays[:, 1] == hx) & (wave_rays[:, 2] == hy)
            px, py = wave_rays[mask, 3:].T
            block = trace(system, px, py, hx, hy)
            for surface, rows in record["trace"].items():
                expected = np.array(rows)[indices[mask]]
                np.testing.assert_array_equal(block.error, expected[:, 0])
                np.testing.assert_array_equal(block.vig, expected[:, 1])
                data = block.at(int(surface))
                actual = np.stack([data[key] for key in ("x", "y", "z", "l", "m", "n")], axis=1)
                np.testing.assert_allclose(actual, expected[:, 2:], rtol=0, atol=1e-9)
            if name in PHASE_TYPES:
                sphere = psf.reference_sphere(primary, trace(primary, [0.], [0.], hx, hy))
                opd, ok = psf.opd_from_trace(system, block, hx=hx, hy=hy, reference=sphere)
                assert np.all(ok)
                np.testing.assert_allclose(opd / (um*1e-3), np.array(record["opdx"])[indices[mask]], rtol=0, atol=1e-6)
            if wave == lens.primary_wave and name != "FRESNELS_second":
                path = block.opl[:, -1] - block.opl[:, 0]
                np.testing.assert_allclose(path, np.array(record["plen"])[mask], rtol=0, atol=1e-9)


@pytest.mark.parametrize("name,columns", [
    ("RGRATING", (1, 14, 15, 16, 18)), ("RGRATING_tangent", (1, 14, 15, 16, 18)),
    ("ELLIGRAT", (1, 3, 4, 5, 6, 10, 14, 17)), ("ELLIGRA2", (1, 3, 4, 5, 6, 14, 18)),
    ("VARLSGRT", (2, 3, 4, 5)), ("TOROGRAT", (1, 2)), ("DGRATING", (1,)), ("BINARY_1", (2, 14, 15, 19, 26)), ("BINARY_1_abs", (14, 15, 19)), ("BINARY_2", (2, 14, 15, 18)),
    ("FZERNPHA", (14, 15, 18, 23)), ("SZERNPHA", (14, 15, 18, 23)), ("AZERNPHA", (14, 15, 18, 23)),
    ("HOLOGRM1", (1, 2, 3, 4, 5, 6, 7)), ("HOLOGRM2", (1, 2, 3, 4, 5, 6, 7)),
    ("FRESNELS", (1, 2, 4)), ("PARAX_XY", (1, 2)),
])
def test_phase_coefficients_control_image_rays_and_path(name, columns):
    system = OpticalSystem(zmx.parse_text(_read(name)["zmx"]))
    variables = [adtrace.Variable(0, "param", col) for col in columns]
    theta = np.array([v.value(system) for v in variables])
    px, py = [0.4, -0.7], [-0.6, 0.2]
    image = system.items[-1].index
    ad = adtrace.trace_ad(system, px, py, variables, theta, 0.3, -0.6).at(image)
    for j, col in enumerate(columns):
        step = 5e-5 * max(abs(theta[j]), 1e-2)
        if (name.startswith("BINARY") or name == "FRESNELS") and col <= 8:
            step /= 5 ** (2*col)
        increment = np.zeros_like(theta)
        increment[j] = step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta + sign*increment),
                             px, py, 0.3, -0.6).at(image) for sign in (1, -1))
        for key in ("x", "y", "l", "m", "opl"):
            diff = (plus[key] - minus[key]) / (2*step)
            np.testing.assert_allclose(ad[key].d[j], diff, rtol=3e-5, atol=2e-12 / step)


@pytest.mark.parametrize("name,active,expected_l", [
    ("FZERNPHA", (True, True, True, True, False), 1.5495781053471438e-5),
    ("SZERNPHA", (True, False, False, False, False), 3.099159309850498e-5),
])
def test_zernike_phase_diffraction_at_normalization_radius(name, active, expected_l):
    lens = zmx.parse_text(_read(name)["zmx"])
    lens.aperture_value = 12.
    surface = lens.surface(1)
    surface.curvature = 0.
    surface.params = {1: 0., 13: 2., 14: 5., 16: 0.2}
    system = OpticalSystem(lens)
    points = np.array([[5., 0.], [3., 4.], [5.*1.0000001, 0.], [5.*1.000001, 0.], [5.*1.000002, 0.]])
    result = trace(system, *(points/6).T).at(1)
    np.testing.assert_allclose(result["l"], expected_l*np.array(active), atol=2e-16, rtol=0)
