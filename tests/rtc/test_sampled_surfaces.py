"""回放 OpticStudio 的测量网格、两种样条和周期面，覆盖文件交换与格点设计变量。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, firstorder, geometry, grid_surface, psf, zmx
from rtc.analysis.cardinal import paraxial_ray
from rtc.grid_data import GridData
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend import rtc_lens
from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces2"
NAMES = ("GRID_SAG", "GRID_SAG_auto", "GRID_SAG_bare", "GRID_SAG_linear", "GRID_PHA", "GRID_PHA_linear", "GRID_SAG_zern",
         "GRID_PHA_pixel", "GRID_PHA_shear", "GRID_PHA_bare", "CUSPLINE", "XCUSPLIN", "PERIODIC", "ODDCOSIN", "RETROREF", "RETROREF_mirror", "ABCDSURF")


def record(name):
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", NAMES)
def test_sampled_surface_roundtrip_and_rays(name, tmp_path):
    native = record(name)
    path = tmp_path / "saved.zmx"
    rtc_lens.write(zmx.parse_text(native["zmx"]), path)
    backend = RtcBackend(path, standalone=True)
    shape = geometry.make(backend.lens.surface(1))
    grid = np.asarray(native["grid"])
    np.testing.assert_allclose(np.column_stack(shape.sag(*grid[:, :2].T)), grid[:, 2:], atol=1e-10, rtol=0)
    assert firstorder.effl(OpticalSystem(backend.lens)) == pytest.approx(native["effl"], rel=1e-9)
    if name != "ABCDSURF":
        for surface, hx, hy, px, py, *expected in native.get("paraxial", ()):
            actual = [backend.operand(op, surface, 2, [hx, hy, px, py]) for op in ("PARX", "PARY", "PATX", "PATY")]
            np.testing.assert_allclose(actual, expected, atol=1e-9, rtol=0)
    for surface, expected in native["trace"].items():
        batch = backend.trace_batch(native["rays"], int(surface))
        expected = np.asarray(expected)
        np.testing.assert_array_equal(np.column_stack((batch.error, batch.vignette)), expected[:, :2])
        actual = np.column_stack((batch.x, batch.y, batch.z, batch.l, batch.m, batch.n))
        np.testing.assert_allclose(actual, expected[:, 2:], atol=1e-9, rtol=0)


@pytest.mark.parametrize("name", [n for n in NAMES if n.startswith("GRID_PHA")])
def test_grid_phase_optical_path(name):
    native = record(name)
    lens = zmx.parse_text(native["zmx"])
    primary = OpticalSystem(lens)
    shape = geometry.make(lens.surface(1))
    grid = np.asarray(native["sphs"])
    row = shape.row()
    order = shape.surface.params[0]
    phase = [order*grid_surface.evaluate(row, x, y, -1)[0]/(2*np.pi) for x, y in grid[:, :2]]
    np.testing.assert_allclose(phase, grid[:, 2], atol=1e-12, rtol=0)
    rays = np.array(native["rays"])
    for w, (um, _) in enumerate(lens.active_wavelengths, 1):
        system = OpticalSystem(lens, wavelength_um=um)
        wave = rays[:, 0] == w
        for hx, hy in np.unique(rays[wave, 1:3], axis=0):
            mask = wave & (rays[:, 1] == hx) & (rays[:, 2] == hy)
            block = trace(system, *rays[mask, 3:].T, hx, hy)
            sphere = psf.reference_sphere(primary, trace(primary, [0.], [0.], hx, hy))
            opd, ok = psf.opd_from_trace(system, block, hx=hx, hy=hy, reference=sphere)
            assert np.all(ok)
            np.testing.assert_allclose(opd / (um*1e-3), np.asarray(native["opdx"])[mask], rtol=0, atol=1e-6)
            if w == lens.primary_wave:
                plen = block.opl[:, -1] - block.opl[:, 0]
                np.testing.assert_allclose(plen, np.asarray(native["plen"])[mask[wave]], rtol=0, atol=1e-9)


def test_grid_phase_reload_uses_the_vertex_plane(tmp_path):
    data = record("GRID_PHA")
    before, row = data["zmx"].split("  TYPE GRID_PHA", 1)
    row = row.replace("  CURV 0.0 ", "  CONI -0.4\n  CURV 0.017857142857142856 ", 1)
    assert "  CONI -0.4" in row
    lens = zmx.parse_text(before + "  TYPE GRID_PHA" + row)
    assert lens.surface(1).curvature == lens.surface(1).conic == 0.
    path = tmp_path/"grid.zmx"
    rtc_lens.write(lens, path)
    backend = RtcBackend(path, standalone=True)
    batch = backend.trace_batch(data["rays"], 4)
    np.testing.assert_allclose(batch.y, np.asarray(data["trace"]["4"])[:, 3], atol=1e-9, rtol=0)


@pytest.mark.parametrize("name,filename", [("GRID_SAG", "sag_given"), ("GRID_SAG_auto", "sag_auto"),
                                           ("GRID_PHA", "phase_given")])
def test_dat_exchange_preserves_native_nodes(name, filename, tmp_path):
    expected = zmx.parse_text(record(name)["zmx"]).surface(1).grid
    phase = name == "GRID_PHA"
    grid = GridData.read_dat(f"WP5b_{filename}.DAT", grid_directory=DATA, phase=phase)
    for unitflag in range(4):
        path = tmp_path / "converted.DAT"
        grid.write_dat(path, unitflag=unitflag, phase=phase)
        actual = GridData.read_dat(path, phase=phase)
        np.testing.assert_allclose((actual.dx, actual.dy, actual.xdec, actual.ydec),
                                   (expected.dx, expected.dy, expected.xdec, expected.ydec), atol=1e-14, rtol=0)
        np.testing.assert_allclose(actual.nodes, expected.nodes, atol=3e-14, rtol=0)


@pytest.mark.parametrize("name,field,columns", [
    ("GRID_SAG", "grid", (16, 23, 24)), ("GRID_SAG_linear", "grid", (16, 23, 24)),
    ("GRID_PHA", "grid", (16, 23, 24)), ("GRID_PHA_shear", "param", (1,)),
    ("GRID_SAG_zern", "param", (2, 14, 15, 16, 18, 20)),
    ("ABCDSURF", "param", tuple(range(1, 9))),
    ("CUSPLINE", "param", (1, 3, 7)), ("XCUSPLIN", "param", (14, 15, 19)),
    ("PERIODIC", "param", (1, 2, 3)), ("ODDCOSIN", "param", (13, 14, 30, 31, 32, 33, 34)),
])
def test_coefficients_move_image_and_optical_path(name, field, columns):
    system = OpticalSystem(zmx.parse_text(record(name)["zmx"]))
    variables = [adtrace.Variable(0, field, col) for col in columns]
    theta = np.array([v.value(system) for v in variables])
    px, py = [.16, -.23, .4], [.32, .12, -.6]
    args = (px, py, .3, -.6)
    image = system.items[-1].index
    actual = adtrace.trace_ad(system, px, py, variables, theta, .3, -.6).at(image)
    for j in range(len(variables)):
        h = 3e-6*max(.1, abs(theta[j]))
        delta = np.zeros_like(theta)
        delta[j] = h
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta+s*delta), *args).at(image)
                       for s in (1, -1))
        for key in ("x", "y", "l", "m", "opl", "phase"):
            np.testing.assert_allclose(actual[key].d[j], (plus[key]-minus[key])/(2*h),
                                       atol=3e-13/h, rtol=2e-5, err_msg=f"{field}{columns[j]} {key}")


def test_abcd_black_box_paraxial_axes_and_wavefront():
    data = record("ABCDSURF")
    lens = zmx.parse_text(data["zmx"])
    for wave, hx, hy, px, py, *expected in data["paraxial"]:
        system = OpticalSystem(lens, lens.active_wavelengths[wave-1][0])
        actual = paraxial_ray(system, 1, hx, hy, px, py)
        np.testing.assert_allclose([actual[k] for k in ("PARX","PARY","PATX","PATY")],
                                   expected, rtol=0, atol=1e-12)
    with pytest.raises(NotImplementedError, match="RayMatrix"):
        psf.opd_rays(system, [0.1], [0.2])


@pytest.mark.parametrize("name,filename", [("XCUSPLIN", "WP5b_spline.DAT"), ("GRID_SAG", "WP5b_sag_given.DAT"),
                                           ("GRID_PHA", "WP5b_phase_given.DAT")])
def test_import_and_export_measured_surface_dat(name, filename, tmp_path):
    lens = zmx.parse_text(record(name)["zmx"])
    expected = record(name)["grid"]
    surface = lens.surface(1)
    surface.grid = None
    if name == "XCUSPLIN":
        surface.params.clear()
        surface.extra.clear()
    lens.import_surface_dat(1, filename, directory=DATA)
    path = tmp_path / filename
    lens.export_surface_dat(1, path)
    lens.import_surface_dat(1, path)
    points = np.array(expected)
    np.testing.assert_allclose(np.column_stack(geometry.make(surface).sag(*points[:,:2].T)),
                               points[:,2:], atol=1e-10, rtol=0)


def test_truncated_grid_keeps_existing_surface(tmp_path):
    lens = zmx.parse_text(record("GRID_SAG")["zmx"])
    surface = lens.surface(1)
    before = geometry.make(surface).sag(.3, .4)
    path = tmp_path / "short.DAT"
    path.write_text("\n".join(("5 5 1 1 0 0 0", "0 0 0 0 0")), encoding="ascii")
    with pytest.raises(ValueError, match="25 grid nodes"):
        lens.import_surface_dat(1, path)
    np.testing.assert_array_equal(geometry.make(surface).sag(.3, .4), before)


@pytest.mark.parametrize("name", ["GRID_SAG_linear", "QFREEFORM_mixed6"])
def test_optional_refraction_normal_follows_intersection_sag(name):
    lens = zmx.parse_text(record(name)["zmx"])
    system = OpticalSystem(lens, sag_normals=True)
    shape = system.items[0].shape
    x, y, h = 1.1, -.65, 1e-5
    _, gx, gy = shape.sag(x, y)
    for axis, slope in enumerate((gx, gy)):
        a, b = (h, 0.) if axis == 0 else (0., h)
        fd = (shape.sag(x+a, y+b)[0]-shape.sag(x-a, y-b)[0])/(2*h)
        assert slope == pytest.approx(float(fd), abs=3e-11)
    start = (np.array([x]), np.array([y]), np.array([-.1]), np.array([[0., 0., 1.]]))
    ray = trace(system, [0.], [0.], start=start).at(1)
    incoming = np.array([0., 0., 1.])
    outgoing = np.array([ray[k][0] for k in ("l","m","n")])
    momentum = outgoing*system.items[0].n_after-incoming*system.n_before(0)
    np.testing.assert_allclose(momentum[:2]+momentum[2]*np.array([gx,gy]), 0., atol=1e-14)
