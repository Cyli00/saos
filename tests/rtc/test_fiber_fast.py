"""对照公开 FICL 的功率和相位、有限源效率及完整光纤设置向量。"""

import cmath
import json
from pathlib import Path

import pytest

from rtc_accuracy import assert_reconciled
from rtc import zmx
from rtc.analysis.fiber import fiber_coupling
from rtc.system import OpticalSystem


CASES = Path(__file__).parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "beams2" / "fiber"


def _data(name):
    return json.loads((TRUTH / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective", "folded", "mixed", "sequential_finite",
                                  "sequential_apodized"])
def test_fast_overlap_power_and_phase(name):
    data = _data(name)
    lens = zmx.parse_text(data["zmx"]) if "zmx" in data else None
    groups = {}
    for args, value in data["FICL"]:
        samp, wave, field, ignore, src, recv, column, pol = args
        if column in (0, 2, 4):
            groups.setdefault((samp, wave, field, ignore, src, recv, pol), {})[column] = value
    for (samp, wave, field, ignore, src, recv, pol), expected in groups.items():
        system = OpticalSystem(lens, lens.wavelengths[wave-1][0]) if lens else CASES / f"{name}.zmx"
        result = fiber_coupling(system, sampling=16 << samp, wave=0 if lens else wave, field=field,
                                ignore_source=bool(ignore), method="fast", source_na=src, receiver_na=recv,
                                polarization=bool(pol))
        assert result.coupling == pytest.approx(expected[0], rel=1e-9, abs=1e-11)
        assert result.coupling == pytest.approx(result.system_efficiency * result.receiver_efficiency, rel=2e-15)
        if 2 in expected:
            assert_reconciled("fraction", [result.amplitude.real, result.amplitude.imag], [expected[2], expected[4]])
            amplitude = complex(expected[2], expected[4])
            assert abs(result.amplitude) == pytest.approx(abs(amplitude), rel=1e-9, abs=1e-18)
            if amplitude:
                assert abs(cmath.phase(result.amplitude / amplitude)) < 2e-9


def test_fast_source_power_and_alignment():
    lens = zmx.parse_text(_data("sequential_finite")["zmx"])
    system = OpticalSystem(lens)
    nominal = fiber_coupling(system, method="fast")
    assert nominal.system_efficiency == pytest.approx(.116301, rel=0., abs=5e-7)
    for _, v, expected in _data("alignment")["rows"]:
        if v[18]:
            continue
        result = fiber_coupling(system, field=v[2], method="fast", sampling=16 << v[0], source_na=(v[4], v[16]),
                                receiver_na=(v[5], v[17]), ignore_source=bool(v[3]), source_angles=v[6:8],
                                receiver_tilt=v[8:10], receiver_decenter=v[10:13], align_source=bool(v[13]),
                                align_receiver=bool(v[14]))
        assert result.coupling == pytest.approx(expected, rel=3e-9, abs=1e-17)
