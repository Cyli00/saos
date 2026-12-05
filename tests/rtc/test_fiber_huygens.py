"""用 OpticStudio 的单双光纤分析与复振幅操作数对账像面重叠积分。"""

import json
from pathlib import Path

import pytest

from rtc_accuracy import assert_reconciled
from rtc import zmx
from rtc.analysis.fiber import fiber_coupling
from rtc.system import OpticalSystem

CASES = Path(__file__).parents[1] / "fixtures" / "cases"
FIBER = CASES.parent / "rtc" / "beams2" / "fiber"


def _case(name):
    reference = json.loads((FIBER / f"{name}.json").read_text(encoding="utf8"))
    source = OpticalSystem(zmx.parse_text(reference["zmx"])) if "zmx" in reference else CASES / f"{name}.zmx"
    return source, reference


@pytest.mark.parametrize("name", ["sequential", "sequential_apodized", "sequential_finite", "reflective", "folded", "mixed", "iris"])
def test_complex_field_and_report(name):
    system, reference = _case(name)
    report = {line.split(":")[0].strip(): float(line.split(":")[1].split()[0])
              for line in reference["report"] if line.startswith(("System Efficiency", "Receiver Efficiency", "Coupling Efficiency"))}
    default = fiber_coupling(system)
    for key, value in (("System Efficiency", default.system_efficiency), ("Receiver Efficiency", default.receiver_efficiency),
                       ("Coupling Efficiency", default.coupling)):
        assert value == pytest.approx(report[key], abs=5.01e-7)
    groups = {}
    for (sampling, wave, field, ignore, src, rcv, code, pol), value in reference["FICL"]:
        if code in (1, 3, 5):
            groups.setdefault((sampling, wave, field, ignore, src, rcv, pol), {})[code] = value
    for (sampling, wave, field, ignore, src, rcv, pol), values in groups.items():
        options = {"wave": wave} if isinstance(system, Path) else {}
        result = fiber_coupling(system, sampling=16 << sampling, field=field, source_na=src, receiver_na=rcv,
                                ignore_source=ignore, polarization=pol, **options)
        assert result.coupling == pytest.approx(values[1], rel=1e-9, abs=0.)
        assert_reconciled("fraction", [result.amplitude.real, result.amplitude.imag], [values[3], values[5]])
        assert result.amplitude == pytest.approx(complex(values[3], values[5]), rel=1e-9, abs=0.)


def test_source_and_receiver_alignment():
    system, _ = _case("sequential_finite")
    reference = json.loads((FIBER / "alignment.json").read_text(encoding="utf8"))
    for _, v, power in reference["rows"]:
        if v[-1]:
            result = fiber_coupling(system, sampling=16 << v[0], field=v[2], source_na=(v[4], v[16]),
                                    receiver_na=(v[5], v[17]), receiver_tilt=v[8:10], receiver_decenter=v[10:13],
                                    source_angles=v[6:8], align_source=v[13], align_receiver=v[14])
            assert result.coupling == pytest.approx(power, rel=1e-9, abs=0.)


def test_clipped_pupil_reference():
    fixture = json.loads((FIBER / "iris_clipping.json").read_text(encoding="utf8"))
    for dx, half_x, half_y, samples, na, real, imag in fixture["rows"]:
        lens = zmx.parse(CASES / "iris.zmx")
        stop = lens.surface(7)
        stop.ap_dx, stop.ap_min, stop.ap_max = dx, half_x, half_y
        system = OpticalSystem(lens)
        if half_x == 2.:
            with pytest.raises(NotImplementedError, match="clipping across both axes"):
                fiber_coupling(system, sampling=samples, receiver_na=na)
        else:
            result = fiber_coupling(system, sampling=samples, receiver_na=na)
            assert result.amplitude == pytest.approx(complex(real, imag), rel=1e-9, abs=0.)


def test_fine_sampling_and_phase_reference():
    fixture = json.loads((FIBER / "huygens_reference.json").read_text(encoding="utf8"))
    system, _ = _case("sequential_finite")
    for reference, samples, receiver, real, imag in fixture["rows"]:
        system.lens.raw["HYPR"] = f"HYPR {reference}"
        result = fiber_coupling(system, sampling=samples, receiver_na=receiver, source_na=.02)
        assert result.amplitude == pytest.approx(complex(real, imag), rel=1e-9, abs=0.)
