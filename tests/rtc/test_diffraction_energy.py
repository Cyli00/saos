import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


WAVE = Path(__file__).parents[1] / "fixtures" / "rtc" / "wave"


@pytest.mark.parametrize("case,field,wave,ref,level", [
    ("sequential", 1, 1, 0, 1), ("sequential", 2, 3, 1, 1),
    ("sequential", 3, 1, 2, 1), ("sequential", 1, 0, 3, 1),
    ("iris", 1, 1, 4, 1), ("reflective", 1, 1, 5, 1),
    ("sequential", 3, 0, 0, 3), ("iris", 1, 1, 0, 2),
    ("sequential", 3, 1, 3, 1),
])
def test_diffraction_energy_against_opticstudio(case, field, wave, ref, level, tmp_path):
    native = json.loads((WAVE / f"{case}.json").read_bytes())
    lens = tmp_path / "energy.zmx"
    lens.write_text(native["zmx"], encoding="utf-16")
    backend = RtcBackend(lens, standalone=True)
    tag = "energy" if level == 1 else "energy-sampling"
    truth = json.loads((WAVE / f"{case}-{tag}.json").read_bytes())
    checked = []
    for op, samp, number, args, expected in truth["operands"]:
        if op in ("DENC", "DENF") and (samp, number, args[0], args[3]) == (level, wave, field, ref):
            actual = backend.operand(op, samp, wave, args)
            assert actual == pytest.approx(expected, abs=1.e-9, rel=1.e-6)
            checked.append((op, args[2]))
    assert set(checked) == {(op, shape) for op in ("DENC", "DENF") for shape in range(1, 5)}


def test_fft_energy_rim_tie_is_reported(tmp_path):
    native = json.loads((WAVE / "iris.json").read_bytes())
    lens = tmp_path / "iris.zmx"
    lens.write_text(native["zmx"], encoding="utf-16")
    backend = RtcBackend(lens, standalone=True)
    with pytest.raises(SaosError, match="pupil rim tie") as failure:
        backend.operand("DENF", 1, 2, [1, 10., 1, 2, 1, 1.])
    assert failure.value.code == ErrorCode.BACKEND_UNSUPPORTED


def test_small_radius_and_inverse_energy_with_independent_image_sampling():
    fixtures = WAVE.parents[1]
    backend = RtcBackend(fixtures / "cases" / "sequential.zmx", standalone=True)
    for op, pupil, wave, args, expected in json.loads((WAVE.parent / "gaps" / "energy-nodes.json").read_bytes()):
        assert backend.operand(op, pupil, wave, args) == pytest.approx(expected, abs=1e-9, rel=1e-6)
