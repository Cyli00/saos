import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_huygens_merit_rows(case):
    backend = RtcBackend(FIXTURES / "cases" / f"{case}.zmx", standalone=True)
    for group in ("extra", "diagnostics", "huygens"):
        rows = json.loads((FIXTURES / "rtc" / "operands" / group / f"{case}.json").read_bytes())["rows"]
        for name, int1, int2, params, expected in rows:
            if name.startswith(("MTH", "CEH")):
                tolerance = 5e-13 if name.startswith("CEH") else 1e-10
                assert backend.operand(name, int1, int2, params) == pytest.approx(
                    expected, rel=1e-9, abs=tolerance), (name, int1, int2, params)


@pytest.mark.parametrize("case", ["sequential","iris"])
def test_admitted_huygens_merit_and_derivative(case):
    import numpy as np
    from saos.protocol import SaosError
    b=RtcBackend(FIXTURES/"cases"/(case+".zmx"),standalone=True)
    b.merit_clear()
    rows=json.loads((FIXTURES/"rtc/operands/extra"/(case+".json")).read_bytes())["rows"]
    allowed=[r for r in rows if r[0].startswith("MTH") and r[1]==1 and r[3][1]==15.]
    b.merit_add([dict(type=n,int1=i,int2=w,data=d,weight=1.) for n,i,w,d,v in allowed])
    assert [r["value"] for r in b.merit_rows()] == pytest.approx([r[-1] for r in allowed],rel=1e-9,abs=0.)
    b.vary(1,"thickness",True)
    jac=np.array(b.merit_jacobian()["variable_effects"]["rows"])[:,0]
    x=b.get_param("1.thickness")
    def values(d):
        b.set_param("1.thickness",x+d)
        return np.array([r["value"] for r in b.merit_rows()])
    assert jac == pytest.approx((values(5e-4)-values(-5e-4))/.001, rel=2e-3,abs=2e-5)
    with pytest.raises(SaosError,match="cycles/mm"):
        b.merit_add([dict(type="MTHS",int1=1,int2=1,data=[2,250],weight=1.)])
    with pytest.raises(SaosError,match="centroid synthesis"):
        b.merit_add([dict(type="CEHX",int2=2,data=[2],weight=1.)])
