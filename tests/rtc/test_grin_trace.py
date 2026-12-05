"""从 OpticStudio 原生处方复算多波长实光线、分段光程和镜头设计变量的切向。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, zmx
from rtc.material import GlassCatalog
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend import rtc_lens
from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "grin"


@pytest.mark.parametrize("file", sorted(DATA.glob("*.json")), ids=lambda f: f.stem)
def test_native_gradient_medium_after_saving(file, tmp_path):
    record = json.loads(file.read_bytes())
    path = tmp_path / "roundtrip.zmx"
    native = zmx.parse_text(record["zmx"])
    rtc_lens.write(native, path)
    backend = RtcBackend(path, standalone=True, glass_dir=DATA / "catalog")
    np.testing.assert_allclose([row["semi_diameter"] for row in backend.surfaces()[1:]],
                               [s.semi_diameter for s in native.surfaces[1:]], rtol=0., atol=1e-9)
    rays = np.asarray(record["rays"])
    for w, (um, _) in enumerate(backend.lens.active_wavelengths, 1):
        indices = np.flatnonzero(rays[:, 0] == w)
        _, hx, hy, px, py = rays[indices].T
        system = OpticalSystem(backend.lens, um, glasses=backend.glasses)
        block = trace(system, px, py, hx, hy)
        assert block.error.tolist() == [0]*len(px)
        for k, measured in record["trace"].items():
            hit = block.at(int(k))
            ref = np.asarray(measured)[indices]
            np.testing.assert_array_equal(block.vig, ref[:, 1])
            np.testing.assert_allclose(np.column_stack([hit[t] for t in ("x","y","z","l","m","n")]),
                                       ref[:, 2:], rtol=0, atol=1e-9)
            path_difference = np.asarray(record["opth"][k])-record["opth"]["1"]
            np.testing.assert_allclose(hit["opl"]-block.opl[:, 0], path_difference[indices], rtol=0, atol=1e-9)


@pytest.mark.parametrize("file,par", [("rod-0.4", 3), ("singlet-0.4", 6), ("cartesian-0.17", 4),
                                     ("bisymmetric-0.17", 4), ("gradium-0.17", 2)])
def test_design_derivatives_through_gradient_media(file, par):
    record = json.loads((DATA / f"{file}.json").read_bytes())
    system = OpticalSystem(zmx.parse_text(record["zmx"]), glasses=GlassCatalog(DATA/"catalog"))
    variables = [adtrace.Variable(0, "param", par), adtrace.Variable(0, "thickness"),
                 adtrace.Variable(1, "curvature")]
    theta = np.array([v.value(system) for v in variables])
    pupil = [.27, -.61], [.38, -.43]
    block = adtrace.trace_ad(system, *pupil, variables, theta, .21, -.37).at(4)
    for j, step in enumerate((1e-4, 2e-4, 1e-6 if file.startswith("rod-") else 5e-6)):
        delta = np.zeros(3)
        delta[j] = step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta+t*delta),
                             *pupil, .21, -.37).at(4) for t in (1, -1))
        for k in ("x", "y", "l", "m", "opl"):
            np.testing.assert_allclose(block[k].d[j], (plus[k]-minus[k])/(2*step), rtol=5e-5, atol=3e-6,
                                       err_msg=f"{variables[j]} {k}")


def test_pupil_tangents_with_gradient_medium_before_stop():
    lens = zmx.parse_text(json.loads((DATA / "singlet-0.4.json").read_bytes())["zmx"])
    lens.surface(1).is_stop = False
    lens.surface(3).is_stop = True
    system = OpticalSystem(lens)
    variables = [adtrace.Variable(0, "param", 3), adtrace.Variable(0, "thickness")]
    theta = np.array([v.value(system) for v in variables])
    pupil = [.27, -.61], [.38, -.43]
    block = adtrace.trace_ad(system, *pupil, variables, theta, .21, -.37).at(4)
    for j, step in enumerate((1e-6, 1e-4)):
        delta = np.eye(2)[j]*step
        plus, minus = (trace(adtrace.system_with_variables(system, variables, theta+t*delta),
                             *pupil, .21, -.37).at(4) for t in (1, -1))
        for key in ("x", "y", "l", "m", "opl"):
            np.testing.assert_allclose(block[key].d[j], (plus[key]-minus[key])/(2*step), atol=1e-7, rtol=0)


@pytest.mark.parametrize("name,param", [("gradium", 8), ("cartesian20", 2)])
def test_discrete_gradient_settings_are_refused_as_design_variables(name, param):
    lens = zmx.parse_text(json.loads((DATA / f"{name}-0.17.json").read_bytes())["zmx"])
    system = OpticalSystem(lens, glasses=GlassCatalog(DATA / "catalog"))
    variable = adtrace.Variable(0, "param", param)
    with pytest.raises(ValueError, match="continuous variable"):
        adtrace.trace_ad(system, [0.], [.1], [variable], [variable.value(system)])


def test_unreconciled_gradient_ghost_path_is_reported():
    from rtc.analysis.ghost import ghost_path

    lens = zmx.parse_text(json.loads((DATA / "rod-0.4.json").read_bytes())["zmx"])
    with pytest.raises(NotImplementedError, match="gradient-index"):
        ghost_path(OpticalSystem(lens), 2, 1)


def test_custom_gradium_catalog_survives_native_rewrite(tmp_path):
    data = json.loads((DATA / "gradium-0.17.json").read_bytes())
    native = data["zmx"].replace("PROFILE.GRD", "CUSTOM PROFILE.GRD")
    lens = zmx.parse_text(native)
    for carried in (None, rtc_lens.carried_lines(native)):
        for filename in ("CUSTOM PROFILE.GRD", "SECOND PROFILE.GRD"):
            lens.gradium_file = filename
            dest = tmp_path / "lens.zmx"
            rtc_lens.write(lens, dest, carried=carried)
            saved = zmx.parse(dest)
            assert saved.gradium_file == filename
            assert saved.coating_file == lens.coating_file


@pytest.mark.parametrize("file", sorted(DATA.glob("*.json")), ids=lambda f: f.stem)
def test_gradient_index_operands_on_both_faces(file, tmp_path):
    record = json.loads(file.read_bytes())
    lens = zmx.parse_text(record["zmx"])
    path = tmp_path / "index.zmx"
    for sample in (record["indices"], *record.get("index_probes", [])):
        lens.surface(1).thickness = sample["thickness"]
        for k, semi in enumerate(sample["semi"], 1):
            lens.surface(k).semi_diameter = semi
            lens.surface(k).semi_fixed = True
        rtc_lens.write(lens, path)
        backend = RtcBackend(path, standalone=True, glass_dir=DATA / "catalog")
        for wave, expected in enumerate(sample["values"], 1):
            measured = [backend.operand(f"I{point}VA", 1, wave, []) for point in range(1, 7)]
            np.testing.assert_allclose(measured, expected, rtol=0, atol=1e-9)


def test_reflection_back_into_gradient_medium_is_reported():
    from rtc.material import Mirror

    lens = zmx.parse_text(json.loads((DATA / "rod-0.4.json").read_bytes())["zmx"])
    lens.surface(2).material = Mirror()
    with pytest.raises(NotImplementedError, match="reflection back into a GRIN medium"):
        OpticalSystem(lens)


@pytest.mark.parametrize("native_file", [False, True], ids=["system", "file"])
def test_beam_and_fiber_analyses_refuse_gradient_media(native_file, tmp_path):
    from rtc.analysis.fiber import fiber_coupling
    from rtc.analysis.gaussian import paraxial_gaussian
    from rtc.analysis.skew_gaussian import skew_gaussian

    lens = zmx.parse_text(json.loads((DATA / "rod-0.4.json").read_bytes())["zmx"])
    if native_file:
        source = tmp_path / "rod.zmx"
        rtc_lens.write(lens, source)
    else:
        source = OpticalSystem(lens)
    for analyse, options in ((paraxial_gaussian, {}), (skew_gaussian, {}),
                             (fiber_coupling, {"method": "fast"}), (fiber_coupling, {"method": "huygens"})):
        with pytest.raises(NotImplementedError, match="gradient-index medium at surface 1"):
            analyse(source, **options)


def test_ghost_analysis_checks_the_visited_media_before_coatings():
    from rtc.analysis.ghost import ghost_path, ghost_surfaces
    from rtc.analysis.ghost_energy import ghost_image
    from rtc.material import Model

    lens = zmx.parse_text(json.loads((DATA / "rod-0.4.json").read_bytes())["zmx"])
    front, gradient = lens.surface(1), lens.surface(3)
    gradient.type, gradient.params, gradient.material = front.type, front.params, front.material
    front.type, front.params, front.material = "STANDARD", {}, Model(1.5, 60.)
    front.coating = "TEST"
    system = OpticalSystem(lens)
    assert ghost_path(system, 1).bounces == (1,)
    with pytest.raises(NotImplementedError, match="gradient-index medium at surface 3"):
        ghost_surfaces(system)
    with pytest.raises(NotImplementedError, match="gradient-index medium at surface 3"):
        ghost_image(system, 2, 1)
