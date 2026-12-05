"""曲面数据和相位的 OpticStudio MFE 真值回放。"""

import json
import math
from pathlib import Path

import pytest

from rtc import zmx
from rtc.material import catalog_dir
from rtc.registry import OPERANDS
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "optim" / "surface_data.json"


class LoadedLens:
    def __init__(self, text):
        self.lens = zmx.parse_text(text)

    def lens_view(self):
        return self.lens


def _case(name):
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"][name]


def _verified(case, op, params):
    _, _, data, _, _, remove, _, orientation = params
    if case == "binary":
        return not (op == "QSLP" and orientation == 1 and 5 <= data <= 8)
    if data >= 11:
        return True
    if remove == 3 or (remove == 2 and case != "sequential"):
        return False
    if data in (9, 10) or (case == "sequential" and remove):
        return True
    if op == "DCRV":
        return case == "sequential" and data in (1, 3, 4)
    return not (op == "DSLP" and orientation == 1 and case != "biconic" and 5 <= data <= 8)


@pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")
@pytest.mark.parametrize("case", ["sequential", "asphere", "biconic"])
def test_surface_map_merit_values(case, tmp_path):
    fixture = _case(case)
    path = tmp_path / "lens.zmx"
    path.write_text(fixture["zmx"], encoding="utf-16")
    backend = RtcBackend(None, standalone=True)
    backend.load(path)
    backend.merit_clear()
    rows = [(op, p, v) for op, p, v in fixture["rows"] if _verified(case, op, p)]
    backend.merit_add([{"type": op, "params": p} for op, p, v in rows])
    for observed, (op, p, truth) in zip(backend.merit_rows(), rows, strict=True):
        assert observed["value"] == pytest.approx(truth, rel=1e-6, abs=5e-12), (op, p)
    if case == "asphere":
        for op, p in (("DCRV", [1, 1]), ("DSAG", [1, 1, 0, 2]), ("DSLP", [1, 1, 1])):
            with pytest.raises(SaosError) as error:
                backend.operand(op, 1, 0, p)
            assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED


def test_binary_phase_and_directional_gradient_in_waves():
    fixture = _case("binary")
    source = LoadedLens(fixture["zmx"])
    for op, p, truth in fixture["rows"]:
        if _verified("binary", op, p):
            assert OPERANDS.evaluate(op, source, *p[:2], p[2:]) == pytest.approx(truth, rel=1e-6, abs=5e-12), (op, p)
        else:
            with pytest.raises(NotImplementedError, match="roundoff"):
                OPERANDS.evaluate(op, source, *p[:2], p[2:])


def test_phase_statistics_follow_active_extended_coefficients():
    source = LoadedLens(_case("binary")["zmx"])
    surface = source.lens.surface(1)
    radius = surface.semi_diameter
    surface.params.update({13: 40, 14: radius, 15: 0.2, 16: 0., 54: 2.5})

    def maximum(op, remove=0):
        return OPERANDS.evaluate(op, source, 1, 0, [4, 1, 0, remove])

    assert maximum("DPHS") == pytest.approx(2.7 / math.tau)
    assert maximum("QSLP") == pytest.approx((0.4 + 80 * 2.5) / (math.tau * radius))
    assert maximum("DPHS", remove=3) == pytest.approx(2.5 / math.tau)
    surface.params[13] = 0
    assert maximum("DPHS", remove=3) == 0.
    surface.type = "BINARY_1"
    with pytest.raises(NotImplementedError, match="Binary 2"):
        maximum("DPHS")


def test_default_data_and_sampling():
    defaults = json.loads(FIXTURE.with_name("surface_defaults.json").read_text(encoding="utf-8"))
    for case, rows in defaults.items():
        source = LoadedLens(_case(case)["zmx"])
        for op, data, sampling, truth in rows:
            assert OPERANDS.evaluate(op, source, 1, 0, [data, sampling]) == pytest.approx(truth, rel=1e-6)
