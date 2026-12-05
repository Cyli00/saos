"""逐列回放偏斜高斯束与折叠、偏心、有限物距的真机操作数。"""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from rtc_accuracy import assert_reconciled
from rtc import zmx
from rtc.analysis.skew_gaussian import skew_gaussian
from rtc.registry import OPERANDS
from rtc.system import OpticalSystem

CASES = Path(__file__).parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "beams2" / "skew"


class Source:
    def __init__(self, lens):
        self.lens = lens

    def lens_view(self):
        return self.lens

    def system(self, wave):
        return OpticalSystem(self.lens, self.lens.wavelengths[wave-1][0], allow_unverified=True)


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded", "sequential_reverse",
                                  "folded_finite", "reflective_biconic", "sequential_plane", "sequential_thin_lens", "mixed"])
def test_skew_operand_replay(case):
    d = json.loads((TRUTH / f"{case}.json").read_text(encoding="utf-8"))
    path = CASES / f"{case}.zmx"
    source = Source(zmx.parse_text(d["zmx"]) if "zmx" in d else zmx.parse(path))
    for args, expected in d["rows"] + d.get("defaults", []):
        start, end, wave, field, offset, waist = args
        if case == "mixed":
            b = skew_gaussian(path, abs(waist), abs(waist), offset, field=field, start=start, end=end, wave=wave)[-1]
            row = b.x if waist < 0 else b.y
            actual = [row.size, row.waist, row.position, row.radius, row.divergence]
        else:
            actual = [OPERANDS.evaluate(op, source, start, end, args[2:]) for op in d["columns"]]
        assert_reconciled("mm", actual[:4], expected[:4])
        assert_reconciled("radian", actual[4], expected[4])
        tolerance = np.full(5, 1e-9)
        if "plane_mirror" in d and start <= 3 <= end <= 4:
            repeatability = max(abs(1 + reflected / incident) for _, incident, reflected in d["plane_mirror"])
            tolerance[2:4] = np.maximum(tolerance[2:4], repeatability)
        assert np.all(np.isclose(actual, expected, rtol=tolerance, atol=0.)), (args, actual, expected)

    system = path if case == "mixed" else OpticalSystem(source.lens)
    beams = skew_gaussian(system)
    rows = [line.split()[1:] for line in d["report"] if line.split() and
            (line.split()[0].isdigit() or line.split()[0] in ("STO", "IMA"))]
    outputs = [getattr(row, axis) for axis in ("y", "x") for row in beams]
    for beam, printed in zip(outputs, rows, strict=True):
        columns = (beam.size, beam.waist, beam.position, beam.radius, beam.divergence, beam.rayleigh)
        for value, number in zip(columns, printed, strict=True):
            if math.isinf(float(number)):
                assert value == float(number)
            else:
                precision = 10. ** (int(number.split("E")[1]) - 5)
                assert value == pytest.approx(float(number), abs=.501 * precision, rel=0.)


def test_skew_plane_wave_at_flat_surface_and_nonsequential_mode():
    system = OpticalSystem(zmx.parse(CASES / "folded.zmx"))
    row = skew_gaussian(system, .08, .04, end=1)[0]
    assert row.x.size == .08
    assert row.y.size == .04
    assert math.isinf(row.x.radius)
    assert not json.loads((TRUTH / "non_sequential.json").read_text(encoding="utf-8"))["available"]
    with pytest.raises(NotImplementedError, match="non-sequential"):
        skew_gaussian(CASES / "non_sequential.zmx")

def test_independent_waists_across_tilt_and_decenter():
    d = json.loads((TRUTH / "sequential_reverse.json").read_text(encoding="utf-8"))
    settings = dict(d["asymmetric_input"])
    lens = zmx.parse_text(d["zmx"])
    system = OpticalSystem(lens, lens.wavelengths[settings.pop("wave")-1][0])
    for row, reference in zip(skew_gaussian(system, **settings), d["asymmetric"], strict=True):
        for axis in ("x", "y"):
            b = getattr(row, axis)
            np.testing.assert_allclose([b.size, b.waist, b.position, b.radius, b.divergence], reference[axis],
                                       rtol=1e-9, atol=0.)
            assert np.linalg.norm(getattr(row, axis+"_direction")) == pytest.approx(1., abs=1e-12)
