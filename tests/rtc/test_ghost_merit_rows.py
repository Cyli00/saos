import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded"])
def test_ghost_rows_against_opticstudio(case):
    recording = json.loads((FIXTURES / "rtc" / "operands" / "ghost" / f"{case}.json").read_bytes())
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for name, first, second, data, expected in recording["rows"]:
        auto_vignetting = name == "GAOI" and data[5] == 1
        posed_magnification = case == "folded" and name == "GPIM" and data[0] == 2 and expected != 0.
        if auto_vignetting or posed_magnification:
            with pytest.raises(SaosError) as exc:
                backend.operand(name, first, second, data)
            assert exc.value.code == ErrorCode.BACKEND_UNSUPPORTED
        else:
            assert backend.operand(name, first, second, data) == pytest.approx(expected, rel=1e-9, abs=1e-10), (
                name, first, second, data)
