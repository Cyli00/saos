"""检查行灵敏度、奇异值与边界上的乘子。"""

import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from rtc.material import catalog_dir

pytestmark = pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")


def test_effects_and_kkt_multiplier_at_a_thickness_limit():
    backend = RtcBackend(Path(__file__).parents[1] / "fixtures/cases/sequential.zmx", standalone=True)
    backend.merit_clear()
    backend.vary(1, "thickness", True)
    backend.merit_add([{"type": "CTVA", "int1": 1, "target": 2, "weight": 4},
                       {"type": "CTGT", "int1": 1, "target": 3, "weight": 1},
                       {"type": "CTVA", "int1": 1, "weight": 0}])
    diag = backend.merit_jacobian()
    assert diag["singular_values"] == pytest.approx([2])
    assert diag["condition_number"] == pytest.approx(1)
    assert [r[0] for r in diag["variable_effects"]["rows"]] == pytest.approx([1, 0, 1])
    assert diag["variable_effects"]["merit"] == pytest.approx([(4 / 5)**0.5])
    run = backend.optimize("auto", max_seconds=30)
    assert backend.get_param("1.thickness") == pytest.approx(3)
    endpoint = run["constraint_diagnostics"]
    assert [r["multiplier"] for r in endpoint["active"]] == pytest.approx([4])
    assert endpoint["stationarity_norm"] < 1e-8


def test_row_percentages_match_the_opticstudio_listing():
    root = Path(__file__).parents[1] / "fixtures"
    truth = json.loads((root / "rtc/optim/contributions.json").read_text(encoding="utf-8"))
    backend = RtcBackend(root / "cases/sequential.zmx", standalone=True)
    backend.merit_clear()
    backend.merit_add(truth["input"])
    assert backend.merit_value() == pytest.approx(truth["merit"], abs=1e-12)
    pct = [r["contribution"] for r in backend.merit_rows()]
    assert pct == pytest.approx([r["contribution"] for r in truth["rows"]], abs=1e-12)
