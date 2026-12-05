import json
from pathlib import Path

import numpy as np
import pytest

from record_extra_operands import parameter_lens
from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures"
TRUTH = DATA / "rtc/operands"
NAMES = {prefix + kind for prefix in ("TC", "XD", *(f"P{i}" for i in range(1, 9)))
         for kind in ("GT", "LT", "VA")}


@pytest.mark.parametrize("path", sorted((TRUTH / "extra").glob("*.json")) + sorted((TRUTH / "shape").glob("*.json")))
def test_surface_editor_values_and_merit_boundaries(path, tmp_path):
    sample = json.loads(path.read_bytes())
    case = sample["case"]
    lens = DATA / "cases" / f"{case}.zmx"
    if "zmx" in sample or sample["variant"] is True:
        lens = tmp_path / path.with_suffix(".zmx").name
        text = sample["zmx"] if "zmx" in sample else parameter_lens(case)
        lens.write_text(text, encoding="utf-16")
    b = RtcBackend(lens, standalone=True)
    rows = [r for r in sample["rows"] if r[0] in NAMES]
    b.merit_clear()
    b.merit_add([dict(type=n,int1=i,int2=j,weight=1.) for n,i,j,d,val in rows])
    for row, (n,i,j,d,expected) in zip(b.merit_rows(), rows, strict=True):
        assert b.operand(n,i,j,d) == pytest.approx(expected, rel=1e-9, abs=0.)
        assert row["value"] == pytest.approx(expected, rel=1e-9, abs=0.)


def test_parameter_rows_hybrid_jacobian(tmp_path):
    path = tmp_path / "even.zmx"
    path.write_text(parameter_lens("sequential"),encoding="utf-16")
    b = RtcBackend(path, standalone=True)
    b.merit_clear()
    b.vary(1,"par1",True)
    b.merit_add([dict(type=n, int1=1, int2=1, weight=1., target=.3 if n.endswith("GT") else -.3)
                 for n in sorted(NAMES)])
    jac = np.array(b.merit_jacobian()["variable_effects"]["rows"])[:,0]
    x = b.get_param("1.par1")
    def values(delta):
        b.set_param("1.par1",x+delta)
        return np.array([r["value"] for r in b.merit_rows()])
    diff = (values(1e-7)-values(-1e-7))/2e-7
    assert jac == pytest.approx(diff, abs=1e-8)
    assert max(diff) == pytest.approx(1.)
