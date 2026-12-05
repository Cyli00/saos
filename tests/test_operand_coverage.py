import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from saos import config
from saos.backend.rtc_merit import merit_operands

DATA = Path(__file__).parent / "fixtures" / "rtc" / "operands"


def read(name):
    return json.loads((DATA / name).read_bytes())


def test_every_public_merit_operand_has_one_disposition():
    names = read("enum.json")["members"].keys()
    groups = read("coverage.json")
    classified = Counter(n for group in groups.values() for rows in group.values() for n in rows)
    assert classified == Counter(names)
    computed = {name for rows in groups["computed"].values() for name in rows}
    assert computed == names & merit_operands()


def test_installed_public_sdk_matches_classification():
    if sys.platform != "win32":
        pytest.skip("OpticStudio SDK requires Windows")
    sdk = Path(config.opticstudio_dir()) / "ZOSAPI_Interfaces.dll"
    if not sdk.is_file():
        pytest.skip("Public OpticStudio SDK unavailable")
    pytest.importorskip("clr")
    import System
    from System.Reflection import Assembly
    enum = Assembly.LoadFrom(str(sdk)).GetType("ZOSAPI.Editors.MFE.MeritOperandType", True)
    members = {str(n): int(System.Convert.ToInt32(System.Enum.Parse(enum, n)))
               for n in System.Enum.GetNames(enum)}
    assert members == read("enum.json")["members"]


@pytest.mark.parametrize(("name","reason"),[("MSWT","nonzero frequencies"),
                                             ("FOUC","shadowgram"),("SCRV","curvature"),("CVIG","vignetting"),
                                             ("BIPF",r"\(rows \[\d+\]\)\. Replace")])
def test_unreconciled_row_reports_why_optimization_cannot_use_it(name, reason):
    from saos.backend.rtc import RtcBackend
    from saos.protocol import ErrorCode, SaosError
    b = RtcBackend(DATA.parents[1] / "cases/sequential.zmx", standalone=True)
    with pytest.raises(SaosError, match=reason) as exc:
        b.merit_add([dict(type=name,int1=1,int2=1,weight=1)])
    assert exc.value.code == ErrorCode.BACKEND_UNSUPPORTED
    assert ". ." not in exc.value.message
