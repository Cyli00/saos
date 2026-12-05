import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend
from saos.protocol import SaosError

DATA = Path(__file__).parents[1] / "fixtures"
NAMES = {"SAGX","SAGY","TSAG","SSLP","SDRV"}


@pytest.mark.parametrize("case", ["sequential","iris"])
def test_local_sag_and_slope(case):
    b = RtcBackend(DATA/"cases"/(case+".zmx"), standalone=True)
    rows = json.loads((DATA/"rtc/operands/shape"/(case+".json")).read_bytes())["rows"]
    active = {}
    for name,i,j,d,expected in rows:
        if name not in NAMES:
            continue
        surface = b.lens.surface(i)
        outside = j == 2 and surface.aperture_code == 1 and np.hypot(*d[:2])*surface.semi_diameter > surface.ap_max
        if name=="SDRV" and d[2] not in (0,1) or name=="SSLP" and outside:
            with pytest.raises(SaosError, match="unverified"):
                b.operand(name,i,j,d)
            continue
        actual = b.operand(name,i,j,d)
        assert actual == pytest.approx(expected,rel=1e-9,abs=1e-13), (name,i,j,d)
        if i == 1 and actual != 0 and name not in active:
            active[name] = dict(type=name,int1=i,int2=j,data=d,weight=1.)
    b.merit_clear()
    b.merit_add(list(active.values()))
    b.vary(1,"radius",True)
    jac = np.array(b.merit_jacobian()["variable_effects"]["rows"])[:,0]
    x = 1. / b.get_param("1.radius")
    def values(delta):
        b.set_param("1.radius",1. / (x+delta))
        return np.array([r["value"] for r in b.merit_rows()])
    assert jac == pytest.approx((values(1e-7)-values(-1e-7))/2e-7, rel=1e-4, abs=1e-8)


@pytest.mark.parametrize("name",["BINARY_3","BINARY_3_break","BINARY_4","BINARY_4_multi","GRID_PHA","GRID_PHA_linear"])
def test_phase_at_local_point(name, tmp_path):
    native = json.loads((DATA/"rtc/surfaces2"/(name+".json")).read_bytes())
    path = tmp_path / (name+".zmx")
    path.write_text(native["zmx"], encoding="utf-16")
    b = RtcBackend(path,standalone=True)
    surface = native.get("surface",1)
    for x,y,value in native["sphs"]:
        assert b.operand("SPHS",surface,1,[x,y]) == pytest.approx(value,rel=1e-9,abs=1e-13)


@pytest.mark.parametrize("path",sorted((DATA/"rtc/operands/modes").glob("*.json")))
def test_phase_slope_and_reference_line_intercept(path,tmp_path):
    data=json.loads(path.read_bytes())
    lens=DATA/"cases"/(data["case"]+".zmx")
    if "zmx" in data:
        lens=tmp_path/(path.stem+".zmx")
        lens.write_text(data["zmx"],encoding="utf-16")
    b=RtcBackend(lens,standalone=True)
    for n,i,j,d,v in data["rows"]:
        if n not in ("BFSD","PSLP","SPHS","SPHD","TSAG"):
            continue
        if n=="BFSD" and (b.lens.surface(i).type!="STANDARD" or j==6) or n=="PSLP" and d[3]==3:
            with pytest.raises(SaosError,match="BFSD|PSLP"):
                b.operand(n,i,j,d)
        else:
            assert b.operand(n,i,j,d)==pytest.approx(v,rel=1e-9,abs=1e-14),(n,i,j,d)


@pytest.mark.parametrize("case", ["sequential","iris"])
def test_point_sag_selector_alias(case):
    rows=json.loads((DATA/"rtc/operands/shape"/(case+".json")).read_bytes())["rows"]
    b=RtcBackend(DATA/"cases"/(case+".zmx"),standalone=True)
    for n,i,j,d,v in rows:
        if n=="OGSS":
            assert b.operand(n,i,j,d)==pytest.approx(v,rel=1e-9,abs=0.)


@pytest.mark.parametrize("case", ["sequential","iris"])
def test_surface_phase_and_best_fit_jacobian(case,tmp_path):
    phase=json.loads((DATA/"rtc/operands/modes"/(case+"-phase.json")).read_bytes())
    path=tmp_path/"phase.zmx"
    path.write_text(phase["zmx"],encoding="utf-16")
    b=RtcBackend(path,standalone=True)
    b.merit_clear()
    b.vary(1,"par15",True)
    b.vary(2,"curvature",True)
    b.merit_add([dict(type=n,int1=i,int2=j,data=d,weight=1.) for n,i,j,d in (
        ("SPHS",1,1,[.3,-.4]),("SPHD",1,0,[-.7,.2]),("PSLP",1,1,[.3,-.4]),
        ("BFSD",2,0,[]),("OGSS",2,0,[.3,-.4]))])
    jac=b.merit_jacobian()

    def values(key, parameter):
        b.set_param(key, parameter)
        return np.array([r["value"] for r in b.merit_rows()])

    for col,key in enumerate(jac["variables"]):
        x=b.get_param(key)
        h=1e-7
        try:
            independent=(values(key, x+h)-values(key, x-h))/(2*h)
        finally:
            b.set_param(key,x)
        assert np.array(jac["variable_effects"]["rows"])[:,col] == pytest.approx(independent, abs=1e-8, rel=1e-5)
