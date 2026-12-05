"""折叠和偏心系统的场曲、畸变与相对照度，以真机请求重放公共入口。"""

import json
import re
from pathlib import Path

import pytest

from rtc_accuracy import assert_reconciled

from rtc import zmx
from rtc.analysis.distortion import grid_distortion
from rtc.analysis.fieldcurve import field_curvature_distortion
from rtc.analysis.illumination import relative_illumination
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


@pytest.fixture(params=["folded", "sequential_explicit"])
def recorded(request, tmp_path):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    truth = json.loads((fixtures / "rtc" / "rays" / f"{request.param}_posed.json").read_text(encoding="utf-8"))
    path = fixtures / truth["source"]
    if path.suffix == ".json":
        prescription = json.loads(path.read_text(encoding="utf-8"))["zmx"]
        path = tmp_path / "posed.zmx"
        path.write_text(prescription, encoding="utf-8")
    return path, truth


def test_posed_field_and_illumination_analyses(recorded):
    path, truth = recorded
    lens = zmx.parse(path)
    modes = {"F_TanTheta": "f_tan_theta", "F_Theta": "f_theta", "Cal_F_TanTheta": "calibrated_f_tan_theta",
             "SMIA_TV": "smia_tv"}
    assert {chart["analysis"] for chart in truth["analyses"]} >= {
        "FieldCurvatureAndDistortion", "GridDistortion", "RelativeIllumination"
    }
    for chart in truth["analyses"]:
        options = chart["options"]
        wave = options.get("Wavelength")
        if chart["analysis"] == "FieldCurvatureAndDistortion":
            curves = field_curvature_distortion(
                lens, wave=wave or 0, distortion=modes[options.get("Distortion", "F_TanTheta")],
                scan="+x" if options.get("ScanType") == "Plus_X" else "+y", aspect=options.get("FieldAspectRatio", 1.))
            for curve, series in zip(curves, chart["series"], strict=True):
                assert_reconciled("degree", curve.angle, series["x"])
                values = (curve.tangential, curve.sagittal, curve.real_height, curve.reference_height, curve.distortion)
                for kind, actual, expected in zip(("mm", "mm", "mm", "mm", "percent"), values,
                                                  series["y"].values(), strict=True):
                    assert_reconciled(kind, actual, expected)
        elif chart["analysis"] == "GridDistortion":
            grid = grid_distortion(lens, wave=wave, ref_field=options.get("Field", 0),
                                   grid_number=options.get("GridNumber", 5), field_width=options.get("FieldWidth", 0.),
                                   aspect=options.get("Aspect", 1.))
            rows = [line.split() for line in chart["text"].splitlines() if re.match(r"\s*-?\d+\s+-?\d+\s+", line)]
            assert_reconciled("percent", grid.percent.ravel(), [float(row[-1].rstrip("%")) for row in rows])
        elif chart["analysis"] == "RelativeIllumination":
            with pytest.raises(NotImplementedError, match="exit pupil reference sphere"):
                relative_illumination(lens, wave=wave, density=options.get("RayDensity", 10))
    with pytest.raises(NotImplementedError, match="principal meridians"):
        field_curvature_distortion(lens, method="coddington")


def test_posed_field_and_illumination_operands(recorded):
    path, truth = recorded
    backend = RtcBackend(path, standalone=True)
    matched = {"DISC", "DISA", "SMIA"}
    measured = {"FCGS": "mm", "FCGT": "mm", "ABCD": "mm", "DISG": "percent", "DIMX": "percent"}
    refused = {"RELI", "EFNO"}
    seen = set()
    for name, int1, int2, data, target in truth["operands"]:
        if name in matched:
            assert backend.operand(name, int1, int2, data) == pytest.approx(target, abs=1e-9, rel=0)
        elif name in measured:
            kind = "mm" if (name == "DISG" and int2 < 0) or (name == "DIMX" and data and data[0]) else measured[name]
            assert_reconciled(kind, backend.operand(name, int1, int2, data), target)
            assert name not in backend.unreconciled([name])
        elif name in refused:
            with pytest.raises(SaosError, match="posed systems") as error:
                backend.operand(name, int1, int2, data)
            assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED
        seen.add(name)
    assert seen >= matched | refused | measured.keys()
