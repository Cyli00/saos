import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_geometric_extrema_native_and_jacobian(case):
    data = json.loads((DATA / "rtc/operands/extra" / (case + ".json")).read_bytes())
    b = RtcBackend(DATA / "cases" / (case + ".zmx"), standalone=True)
    for name, i, j, d, expected in data["rows"]:
        if name in ("GMTN", "GMTX"):
            assert b.operand(name,i,j,d) == pytest.approx(expected, rel=1e-9, abs=1e-15)
    b.merit_clear()
    b.vary(1, "thickness", True)
    b.merit_add([dict(type=n,int1=1,int2=2,data=[2,15,0,1],weight=1.) for n in ("GMTN","GMTX")])
    jac = np.array(b.merit_jacobian()["variable_effects"]["rows"])[:,0]
    x = b.get_param("1.thickness")
    def values(delta):
        b.set_param("1.thickness",x+delta)
        return np.array([r["value"] for r in b.merit_rows()])
    assert jac == pytest.approx((values(1e-5)-values(-1e-5))/2e-5, rel=1e-4, abs=1e-9)
