"""从真机原生文件回放有清孔径和机械半径之别的边厚、瞳位置与 OPD 厚度解。"""

import json
from pathlib import Path

import pytest

from rtc.material import catalog_dir
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

PROBES = json.loads((Path(__file__).parents[1] / "fixtures/rtc/optim/solve_limits.json").read_text(encoding="utf-8"))
pytestmark = pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")


@pytest.mark.parametrize("row", PROBES, ids=lambda r: f"{r['case']}-{r['index']}-{r['kind']}")
def test_thickness_solve_at_special_pupil_coordinates(row, tmp_path):
    path = tmp_path / "solve.zmx"
    path.write_text(row["zmx"], encoding="utf-8", newline="")
    if row["kind"] == "OpticalPathDifference" and row["accepted"]["PupilZone"] == 0:
        assert row["before"] > 1e9 and row["after"] == row["before"]
        assert row["image_opdc"] == 0
        with pytest.raises(SaosError) as error:
            RtcBackend(path, standalone=True)
        assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED
        return
    backend = RtcBackend(path, standalone=True)
    key = f"{row['index']}.thickness"
    assert backend.get_param(key) == pytest.approx(row["before"], abs=1e-9, rel=1e-9)
    backend.set_param(*row["edit"])
    assert backend.get_param(key) == pytest.approx(row["after"], abs=1e-9, rel=1e-9)
