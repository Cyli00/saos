"""高制造良率向导和 HYLD 在基准及加强面光焦度的镜头上同原生结果对账。"""

import json
from itertools import groupby
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "desens"


@pytest.mark.parametrize("case", ["sequential", "iris"])
@pytest.mark.parametrize("variant", ["nominal", "stress"])
def test_high_yield_wizard_and_rays(case, variant, tmp_path):
    reference = json.loads((FIXTURES / f"{case}.json").read_bytes())["variants"][variant]["yield"]
    rtc = RtcBackend(None, standalone=True)
    try:
        rtc.load(FIXTURES / f"{case}_{variant}.zmx")
        for surface, wave, hx, hy, px, py, expected, *_ in reference["rays"]:
            result = rtc.operand("HYLD", surface, wave, [hx, hy, px, py])
            assert abs(result - expected) <= max(1e-6, 1e-6 * abs(expected)), (surface, wave, hx, hy, px, py)
        rtc.merit_clear()
        rtc.merit_wizard({"manufacturing_yield_weight": reference["weight"]})
        saved = tmp_path / "yield.zmx"
        rtc.save_as(saved)
    finally:
        rtc.close()
    rows = [row for row in zmx.parse(saved).mfe if row.op != "BLNK"]
    layout = [[op, len(list(group))] for op, group in groupby(row.op for row in rows)]
    assert layout == reference["layout"]
    for is_yield, expected_lines in ((True, reference["wizard_rows"]), (False, reference["nominal_rows"])):
        selected = [row for row in rows if (row.op == "HYLD") == is_yield]
        for row, line in zip(selected, expected_lines, strict=True):
            op, *numbers = line.split()
            assert row.op == op
            expected = np.array(numbers, dtype=float)
            assert np.all(np.abs(row.numbers - expected) <= np.maximum(1e-6, 1e-6 * np.abs(expected)))
