"""通过公开分析函数、操作数和评价函数入口回放 OpticStudio 几何分析。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.fans import ray_fans
from saos.backend.rtc import RtcBackend

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "rays"
NAMES = ("sequential", "sequential_weights", "sequential_x", "iris", "reflective", "iris_vignetting", "iris_no_apertures", "reflective_no_obscuration")


@pytest.fixture(params=NAMES)
def recorded(request, tmp_path):
    name = request.param
    data = json.loads((TRUTH / f"{name}.json").read_text(encoding="utf-8"))
    file = CASES / f"{name}.zmx"
    if "zmx" in data:
        file = tmp_path / f"{name}.zmx"
        file.write_text(data["zmx"], encoding="utf-8")
    return data, file


def test_fan_series(recorded):
    data, file = recorded
    lens = zmx.parse(file)
    kinds = {"RayFan": "transverse", "OpticalPathFan": "opd", "PupilAberrationFan": "pupil"}
    for analysis in data["analyses"]:
        if analysis["analysis"] not in kinds:
            continue
        kind = kinds[analysis["analysis"]]
        opt = analysis["options"]
        fans = ray_fans(lens, kind, field=opt.get("Field", 0), surface=opt.get("Surface"), rays=opt.get("NumberOfRays", 20), wave=opt.get("Wavelength", 0),
                        tangential=opt.get("Tangential", "Y")[-1].lower(), sagittal=opt.get("Sagittal", "X")[-1].lower(),
                        check_apertures=opt.get("CheckApertures", True), vignetted_pupil=opt.get("VignettedPupil", True))
        curves = {(f.field, f.direction, f.wave): f for f in fans}
        waves = {f"{um:.6f}": i for i, (um, _) in enumerate(lens.active_wavelengths, 1)}
        for i, series in enumerate(analysis["series"]):
            for label, values in series["y"].items():
                if label == "None":
                    continue
                curve = curves.pop((opt.get("Field", i // 2 + 1), ("tangential", "sagittal")[i % 2], waves[label]))
                np.testing.assert_allclose(curve.pupil, series["x"], atol=1e-14, rtol=0)
                np.testing.assert_allclose(curve.values, np.asarray(values, float), atol=1e-6, rtol=0,
                                           err_msg=f"{file.stem} {kind} {opt} curve {i} {label}")
        assert not curves


def test_fan_operands_and_merit_rows(recorded):
    data, file = recorded
    backend = RtcBackend(file, standalone=True)
    for op, surf, wave, h, value in data["operands"]:
        if op.startswith("RS"):
            continue
        assert backend.operand(op, surf, wave, h) == pytest.approx(value, abs=1e-9, rel=0), (op, surf, wave, h)
    for group in data["groups"]:
        backend.merit_clear()
        backend.merit_add(group["rows"])
        np.testing.assert_allclose([r["value"] for r in backend.merit_rows()], group["values"], atol=1e-9, rtol=0)


def test_mixed_ray_fan_requires_group_trace():
    with pytest.raises(NotImplementedError, match="NONSEQ"):
        ray_fans(zmx.parse(CASES / "mixed.zmx"))


def test_geometric_analyses_respect_saved_image_space_and_pupil_settings():
    from rtc.analysis.colour import longitudinal_aberration
    from rtc.analysis.spot import standard_spot

    lens = zmx.parse(CASES / "sequential.zmx")
    lens.raw["FTYP"] = "FTYP 0 0 3 3 0 0 1 3"
    for analysis in (ray_fans, standard_spot, longitudinal_aberration):
        with pytest.raises(NotImplementedError, match="afocal"):
            analysis(lens)
    lens.raw["FTYP"] = "FTYP 0 0 3 3 0 0 0 3"
    uniform = standard_spot(lens)
    lens.apodization, lens.apodization_factor = "Gaussian", 1.0
    assert standard_spot(lens)[0].rms < uniform[0].rms


def test_spot_sizes_and_operands(recorded):
    from rtc.analysis.spot import standard_spot

    data, file = recorded
    lens = zmx.parse(file)
    for analysis in data["analyses"]:
        opt = analysis["options"]
        if analysis["analysis"] != "StandardSpot":
            continue
        args = dict(wave=opt.get("Wavelength", 0), density=opt.get("RayDensity", 6),
                    pattern=opt.get("Pattern", "Hexapolar").lower(), reference=opt.get("ReferTo", "chief").lower())
        if args["pattern"] == "dithered":
            with pytest.raises(NotImplementedError, match="Dithered"):
                standard_spot(lens, **args)
            continue
        results = standard_spot(lens, **args)
        for s in results:
            expected = [analysis["spot"][key][s.field - 1][0] for key in ("rms_radius", "geo_radius")]
            np.testing.assert_allclose(1000*np.array([s.rms, s.geo]), expected, rtol=1e-6, atol=1e-9)
    backend = RtcBackend(file, standalone=True)
    geometry = json.loads((TRUTH / f"{file.stem}_geometry.json").read_text(encoding="utf-8"))
    for name, i, w, h, value in data["operands"] + geometry["operands"]:
        if name in ("RSCE", "RSCH", "RSRE", "RSRH", "CENX", "CENY", "CNPX", "CNPY", "CNAX", "CNAY", "SFNO", "TFNO"):
            assert backend.operand(name, i, w, h) == pytest.approx(value, rel=1e-6, abs=1e-12), (name, i, w, h)


def test_field_curves(recorded):
    from rtc.analysis.fieldcurve import field_curvature_distortion

    _, file = recorded
    lens = zmx.parse(file)
    data = json.loads((TRUTH / f"{file.stem}_geometry.json").read_text(encoding="utf-8"))
    for a in data["analyses"]:
        if a["analysis"] != "FieldCurvatureAndDistortion":
            continue
        opts = a["options"]
        mode = opts.get("Distortion", "F_TanTheta").lower().replace("tantheta", "tan_theta").replace("cal_", "calibrated_")
        curves = field_curvature_distortion(lens, wave=opts.get("Wavelength", 0), distortion=mode,
                                            scan="+x" if opts.get("ScanType") == "Plus_X" else "+y")
        for c, series in zip(curves, a["series"], strict=True):
            np.testing.assert_allclose(c.angle, series["x"], atol=1e-13, rtol=0)
            for k, values in (("Sag Shift", c.sagittal), ("Tan Shift", c.tangential), ("Real Height", c.real_height),
                              ("Ref. Height", c.reference_height), ("Distortion", c.distortion)):
                np.testing.assert_allclose(values, series["y"][k], atol=1e-9, rtol=0, err_msg=f"{file.stem} {opts} {k}")


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective"])
def test_coddington_focus_at_a_principal_meridian(case):
    from rtc.analysis.fieldcurve import coddington_focus
    from rtc.system import OpticalSystem
    from rtc.trace import trace

    system = OpticalSystem(zmx.parse(CASES / f"{case}.zmx"))
    pupil = np.array([1e-5, -1e-5, 0., 0.])
    for hx, hy in ((.6, 0.), (0., .6)):
        rays = trace(system, pupil, np.roll(pupil, 2), hx, hy)
        slopes = np.column_stack((rays.l[:, -1], rays.m[:, -1]))/rays.n[:, -1, None]
        positions = np.column_stack((rays.x[:, -1], rays.y[:, -1])) - slopes*rays.z[:, -1, None]
        ds = slopes[::2] - slopes[1::2]
        focus = -((positions[::2]-positions[1::2])*ds).sum(axis=1)/(ds*ds).sum(axis=1)
        np.testing.assert_allclose(coddington_focus(system, hx, hy)[0], focus[::-1] if hx else focus, atol=4e-9, rtol=0)


def test_focus_steps_and_common_reference(recorded):
    from rtc.analysis.spot import full_field_spot, through_focus_spot

    _, file = recorded
    data = json.loads((TRUTH / f"{file.stem}_focus.json").read_text(encoding="utf-8"))
    lens = zmx.parse(file)
    by_field = full_field_spot(lens)
    spots_by_offset = {}
    for spot in through_focus_spot(lens):
        spots_by_offset.setdefault(spot.focus_mm, []).append(spot)
    backend = RtcBackend(file, standalone=True)
    for name, i, j, h, value in data["operands"]:
        assert backend.operand(name, i, j, h) == pytest.approx(value, rel=1e-9, abs=1e-14)
    for sample in data["samples"]:
        measured = np.asarray([list(map(float, xy)) for xy in re.findall(r"Image coordinate\s*:\s*(\S+)\s+(\S+)", sample["text"])])
        for s in spots_by_offset[sample["offset"]]:
            row = s.field-1
            np.testing.assert_allclose(s.reference, measured[row], atol=5e-8, rtol=0)
            for key, radius in (("rms_radius", s.rms), ("geo_radius", s.geo)):
                assert radius*1000 == pytest.approx(sample["spot"][key][row][0], abs=1e-9, rel=1e-9)
            if s.focus_mm == 0:
                np.testing.assert_allclose(by_field[s.field], s.intercepts-measured[0], rtol=0, atol=5e-8)
                np.testing.assert_allclose(full_field_spot(lens, field=s.field)[s.field], by_field[s.field], atol=1e-12)


def test_colour_curves_and_operands(recorded):
    from rtc.analysis.colour import chromatic_focal_shift, lateral_color, longitudinal_aberration

    _, path = recorded
    g = json.loads((TRUTH / f"{path.stem}_geometry.json").read_text(encoding="utf-8"))
    lens = zmx.parse(path)
    backend = RtcBackend(path, standalone=True)
    for op, i, j, h, value in g["operands"]:
        if op in ("AXCL", "LONA", "SPCH", "LACL", "FCGS", "FCGT"):
            assert backend.operand(op, i, j, h) == pytest.approx(value, abs=1e-9, rel=0)
    for a in g["analyses"]:
        if a["analysis"] not in ("LateralColor", "LongitudinalAberration", "FocalShiftDiagram"):
            continue
        s, = a["series"]
        if a["analysis"] == "LongitudinalAberration":
            x, series = longitudinal_aberration(lens)
            rows = list(series.values())
        elif a["analysis"] == "LateralColor":
            x, offsets, airy = lateral_color(lens, all_wavelengths=a["options"].get("AllWavelengths", False),
                                             real=a["options"].get("UseRealRays", True))
            rows = [*(offsets.values() if isinstance(offsets, dict) else [offsets]), airy, -airy]
        else:
            x, shift = chromatic_focal_shift(lens)
            rows = [shift]
        np.testing.assert_allclose(x, s["x"], atol=1e-13, rtol=0)
        for predictions, values in zip(rows, s["y"].values(), strict=True):
            np.testing.assert_allclose(predictions, values, atol=1e-6, rtol=0, err_msg=a["analysis"])


@pytest.mark.parametrize("file", sorted(TRUTH.glob("*_cardinal.json")), ids=lambda f: f.stem)
def test_cardinal_subgroups(file, tmp_path):
    data = json.loads(file.read_text(encoding="utf-8"))
    path = tmp_path / "cardinal.zmx"
    path.write_text(data["zmx"], encoding="utf-8")
    backend = RtcBackend(path, standalone=True)
    for name, i, j, h, value in data["operands"]:
        assert backend.operand(name, i, j, h) == pytest.approx(value, rel=1e-9, abs=1e-12), (name, i, j, h)


def test_paraxial_operands(recorded):
    _, path = recorded
    data = json.loads((TRUTH / f"{path.stem}_geometry.json").read_text(encoding="utf-8"))
    backend = RtcBackend(path, standalone=True)
    for name, i, j, h, value in data["operands"]:
        if name in ("EFLX", "EFLY", "POWR", "PARX", "PARZ", "PARR", "PARA", "PARB", "PARC", "PANA", "PANB", "PANC", "PATX"):
            assert backend.operand(name, i, j, h) == pytest.approx(value, rel=1e-9, abs=1e-12), (name, i, j, h)


def test_footprint_and_vignetting_text(recorded):
    import re

    from rtc.analysis.footprint import footprint, vignetting_plot

    _, path = recorded
    lens = zmx.parse(path)
    analyses = json.loads((TRUTH / f"{path.stem}_geometry.json").read_text(encoding="utf-8"))["analyses"]
    texts = {a["analysis"]: a["text"].replace("\r", "") for a in analyses if not a["options"]}
    f = footprint(lens)
    rows = dict(re.findall(r"(?m)^([A-Za-z ]+?)\s*=\s*([-+0-9E.]+)", texts["FootprintSettings"]))
    for i, axis in enumerate("XY"):
        for label, value in (("Minimum", f.minimum[i]), ("Maximum", f.maximum[i])):
            assert value == pytest.approx(float(rows[f"Ray {axis} {label}"]), rel=5e-7, abs=5e-13)
    assert f.max_radius == pytest.approx(float(rows["Maximum Radius"]), rel=5e-7)
    v = vignetting_plot(lens)
    fields, frac = np.array(re.findall(r"(?m)^\s*([-+.0-9]+)\s+([-+.0-9]+)\s*$", texts["VignettingDiagramSettings"]), float).T
    np.testing.assert_allclose(v["field"], fields, atol=5e-7, rtol=0)
    np.testing.assert_array_equal(v["count"], np.rint(frac*v["total"]))
    np.testing.assert_allclose(v["fraction"], frac, atol=5e-7, rtol=0)


def test_grid_distortion_and_operands(recorded):
    import re

    from rtc.analysis.distortion import grid_distortion

    _, path = recorded
    data = json.loads((TRUTH / f"{path.stem}_geometry.json").read_text(encoding="utf-8"))
    backend = RtcBackend(path, standalone=True)
    for name, i, j, h, value in data["operands"]:
        if name in ("DIMX", "DISA", "DISC", "DISG", "ABCD"):
            tol = {"ABCD": 5e-8, "DISG": 5e-7}.get(name, 1e-9)
            assert backend.operand(name, i, j, h) == pytest.approx(value, abs=tol, rel=1e-9), (name, i, j, h)
    for a in data["analyses"]:
        if a["analysis"] != "GridDistortion":
            continue
        g = grid_distortion(zmx.parse(path), wave=a["options"].get("Wavelength"))
        table = [line.split() for line in a["text"].splitlines() if re.match(r"\s*-?\d+\s+-?\d+\s+", line)]
        np.testing.assert_allclose(g.percent.ravel(), [float(row[-1].rstrip("%")) for row in table], atol=5.01e-7, rtol=0)
        smia = float(re.search(r"SMIA TV distortion:\s*([-+0-9.eE]+)", a["text"])[1])
        assert g.smia_tv == pytest.approx(smia, abs=5.01e-5, rel=0)


def test_footprint_surface_and_vignette_selection(recorded):
    from rtc.analysis.footprint import footprint

    _, path = recorded
    lens = zmx.parse(path)
    for row in json.loads((TRUTH / f"{path.stem}_footprints.json").read_text(encoding="utf-8")):
        k, f, w, density, delete = row["settings"]
        values = dict(re.findall(r"(?m)^([A-Za-z ]+?)\s*=\s*([-+0-9E.]+)", row["text"]))
        spot = footprint(lens, surface=k, field=f, wave=w, density=("ring", 10, 15)[density], include_vignetted=not delete)
        for i, axis in enumerate("XY"):
            for metric, actual in (("Minimum", spot.minimum[i]), ("Maximum", spot.maximum[i])):
                assert actual == pytest.approx(float(values[f"Ray {axis} {metric}"]), abs=5e-13, rel=5e-7)
        assert spot.max_radius == pytest.approx(float(values["Maximum Radius"]), rel=5e-7)
        if density:
            assert spot.fraction*100 == pytest.approx(float(values["Percentage of rays through"]), abs=.005)


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective"])
def test_smia_field_scans_and_reference_fields(case):
    from rtc.analysis.distortion import grid_distortion
    from rtc.analysis.fieldcurve import field_curvature_distortion

    path = CASES / f"{case}.zmx"
    backend = RtcBackend(path, standalone=True)
    data = json.loads((TRUTH / f"{case}_auxiliary.json").read_text(encoding="utf-8"))
    for name, i, j, h, value in data["operands"]:
        assert backend.operand(name, i, j, h) == pytest.approx(value, rel=1e-9, abs=1e-10)
    lens = zmx.parse(path)
    for a in json.loads((TRUTH / f"{case}_scans.json").read_text(encoding="utf-8")):
        opt = a["options"]
        if a["analysis"] == "GridDistortion":
            g = grid_distortion(lens, ref_field=opt["Field"], grid_number=opt["GridNumber"],
                                aspect=opt["Aspect"], field_width=opt["FieldWidth"])
            table = [line.split() for line in a["text"].splitlines() if re.match(r"\s*-?\d+\s+-?\d+\s+", line)]
            np.testing.assert_allclose(g.percent.ravel(), [float(row[-1].rstrip("%")) for row in table], atol=5.1e-7, rtol=0)
            assert g.smia_tv == pytest.approx(float(re.search(r"SMIA TV distortion:\s*([-+0-9.eE]+)", a["text"])[1]), abs=5e-5)
        else:
            scan = {"Plus_X": "+x", "Plus_Y": "+y", "Minus_X": "-x", "Minus_Y": "-y"}[opt.get("ScanType", "Plus_Y")]
            curves = field_curvature_distortion(lens, distortion="smia_tv", aspect=opt["FieldAspectRatio"], scan=scan)
            for curve, series in zip(curves, a["series"], strict=True):
                np.testing.assert_allclose(curve.distortion, series["y"]["None"], atol=1e-9, rtol=0)
