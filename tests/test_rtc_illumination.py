"""相对照度、等效 F 数和窄光阑的 OpticStudio 24.1 离线回放。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.illumination import relative_illumination
from rtc.registry import OPERANDS
from saos.backend.rtc import RtcBackend

CASES = Path(__file__).parent / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "rays"


@pytest.mark.parametrize("name,tolerance", [
    ("sequential", 1e-6), ("sequential_weights", 1e-6), ("sequential_x", 1e-6),
    ("reflective", 1e-6), ("reflective_no_obscuration", 1e-6),
    ("iris", 3.1e-4), ("iris_vignetting", 7e-5), ("iris_no_apertures", 1.8e-4),
])
def test_illumination_curves_and_operands(name, tolerance, tmp_path):
    case = json.loads((TRUTH / f"{name}.json").read_text(encoding="utf-8"))
    truth = json.loads((TRUTH / f"{name}_geometry.json").read_text(encoding="utf-8"))
    path = CASES / f"{name}.zmx"
    if "zmx" in case:
        path = tmp_path / f"{name}.zmx"
        path.write_text(case["zmx"], encoding="utf-8")
    lens = zmx.parse(path)
    for recorded in truth["analyses"]:
        if recorded["analysis"] != "RelativeIllumination":
            continue
        options = recorded["options"]
        result = relative_illumination(lens, wave=options.get("Wavelength"), density=options.get("RayDensity", 10))
        series, = recorded["series"]
        np.testing.assert_allclose(result.field, series["x"], rtol=0, atol=1e-13)
        np.testing.assert_allclose(result.relative_illumination, series["y"]["Rel. Ill"], rtol=tolerance)
        np.testing.assert_allclose(result.effective_f_number, series["y"]["Effective F/#"], rtol=tolerance)
        assert result.reconciled is False
    backend = RtcBackend(path, standalone=True)
    for op, n, w, data, expected in truth["operands"]:
        if op in ("RELI", "EFNO"):
            actual = backend.operand(op, n, w, data)
            # 后端载入时会重算自动半径，iris_vignetting 面 5 从 2.88831 变为 2.95326 mm。
            operand_tolerance = 3.4e-4 if name == "iris_vignetting" else tolerance
            assert actual == pytest.approx(expected, rel=operand_tolerance), (op, n, w, data)
    assert all(not OPERANDS.table()[op].reconciled for op in ("RELI", "EFNO"))


def test_slit_illumination_uses_measured_aperture_edges(tmp_path):
    slits = json.loads((TRUTH / "illumination_slits.json").read_text(encoding="utf-8"))
    for slit in slits:
        path = tmp_path / f"slit-{slit['x_half']}.zmx"
        path.write_text(slit["zmx"], encoding="utf-8")
        f_number = RtcBackend(path, standalone=True).operand("EFNO", 10, 2, [1., 0.])
        assert f_number == pytest.approx(slit["efno"], rel=1e-6)


def test_single_obscured_cell_measures_projected_solid_angle():
    source = json.loads((TRUTH / "iris_no_apertures.json").read_bytes())
    records = json.loads((TRUTH.parent / "gaps" / "illumination-cells.json").read_bytes())
    for field, x, y, clear_fno, masked_fno in records:
        lens = zmx.parse_text(source["zmx"])
        aperture = lens.surface(1)
        aperture.aperture_code = 5
        aperture.ap_min = aperture.ap_max = .06
        areas = []
        for dx, dy in ((20., 20.), (x, y)):
            aperture.ap_dx, aperture.ap_dy = dx, dy
            illumination = relative_illumination(lens, density=10, intervals=1, wave=2)
            areas.append(illumination.projected_solid_angle[0 if field == 1 else 1])
        blocked_area = np.pi / 4 * (clear_fno**-2 - masked_fno**-2)
        assert areas[0] - areas[1] == pytest.approx(blocked_area, abs=1e-12, rel=1e-9)
