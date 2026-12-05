"""通过公开分析函数、操作数和评价函数入口回放 OpticStudio 几何分析。"""

from __future__ import annotations

import json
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
        fans = ray_fans(lens, kind, rays=opt.get("NumberOfRays", 20), wave=opt.get("Wavelength", 0),
                        tangential=opt.get("Tangential", "Y")[-1].lower(), sagittal=opt.get("Sagittal", "X")[-1].lower(),
                        check_apertures=opt.get("CheckApertures", True), vignetted_pupil=opt.get("VignettedPupil", True))
        curves = {(f.field, f.direction, f.wave): f for f in fans}
        waves = {f"{um:.6f}": i for i, (um, _) in enumerate(lens.active_wavelengths, 1)}
        for i, series in enumerate(analysis["series"]):
            for label, values in series["y"].items():
                if label == "None":
                    continue
                curve = curves.pop((i // 2 + 1, ("tangential", "sagittal")[i % 2], waves[label]))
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
