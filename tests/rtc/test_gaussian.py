"""近轴高斯束文本列和双精度操作数的离线对账。"""

import json
import math
from functools import lru_cache
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.gaussian import paraxial_gaussian
from rtc.registry import OPERANDS
from rtc.system import OpticalSystem

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "beams"
NAMES = ("sequential", "iris", "folded", "reflective", "folded_finite", "reflective_toroidal", "reflective_biconic")


class Source:
    def __init__(self, lens):
        self.lens = lens
        self.system = lru_cache(maxsize=8)(self._system)

    def lens_view(self):
        return self.lens

    def _system(self, wave):
        return OpticalSystem(self.lens, self.lens.wavelengths[wave - 1][0])


@pytest.mark.parametrize("case", NAMES)
def test_gaussian_operands_and_report(case):
    data = json.loads((TRUTH / f"{case}.json").read_text(encoding="utf8"))
    lens = zmx.parse_text(data["zmx"]) if "zmx" in data else zmx.parse(CASES / f"{case}.zmx")
    src = Source(lens)
    for args, expected in data["rows"]:
        actual = [OPERANDS.evaluate(op, src, *args[:2], args[2:]) for op in data["columns"]]
        assert actual == pytest.approx(expected, rel=1e-9, abs=0)
    for line in data["report"]:
        if line.strip() in ("X-Direction:", "Y-Direction:"):
            rows = iter(paraxial_gaussian(src.system(lens.primary_wave), axis=line.strip()[0].lower()))
        values = line.split()
        if len(values) == 7 and (values[0] in ("STO", "IMA") or values[0].isdecimal()):
            row = next(rows)
            assert [row.size, row.waist, row.position, row.radius, row.divergence, row.rayleigh] == pytest.approx(
                list(map(float, values[1:])), rel=5e-6, abs=0)
        if values and values[0] == "IMA":
            assert next(rows, None) is None


def test_mixed_glass_plate_propagates_both_defining_rays():
    data = json.loads((TRUTH / "mixed.json").read_text(encoding="utf8"))
    assert data["available"]
    for args, expected in data["rows"]:
        surface, wave, use_x, waist, offset, m2 = args
        if surface:
            row = paraxial_gaussian(CASES / "mixed.zmx", waist, offset, m2, "x" if use_x else "y", wave=wave)[surface - 1]
            assert [row.size, row.waist, row.position, row.radius, row.divergence, row.rayleigh] == pytest.approx(
                expected, rel=1e-9, abs=0.)


def test_non_sequential_mode_has_no_paraxial_gaussian_beam():
    assert not json.loads((TRUTH / "non_sequential.json").read_text(encoding="utf8"))["available"]
    with pytest.raises(NotImplementedError, match="non-sequential"):
        paraxial_gaussian(CASES / "non_sequential.zmx")


@pytest.mark.parametrize("args", [{"m2": .5}, {"waist": 0}, {"axis": "z"}, {"waist_distance": math.nan}])
def test_invalid_beam(args):
    with pytest.raises(ValueError):
        paraxial_gaussian(OpticalSystem(zmx.parse(CASES / "sequential.zmx")), **args)
