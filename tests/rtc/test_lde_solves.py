"""从真机文件建镜头，改上游面，逐项回放 ZOS-API 的单元格读数。"""

import json
from pathlib import Path

import pytest

from saos.backend.rtc import RtcBackend
from rtc.material import catalog_dir

PROBES = json.loads((Path(__file__).parents[1] / "fixtures/rtc/optim/solves.json").read_text(encoding="utf-8"))["probes"]
pytestmark = pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")


@pytest.mark.parametrize("name", PROBES)
def test_solve_follows_upstream_edits_after_native_round_trip(name, tmp_path):
    row = PROBES[name]
    column, kind = name.split(".")
    column = "semi_diameter" if column == "SemiDiameter" else column.lower()
    path = tmp_path / "input.zmx"
    path.write_text(row["zmx"], encoding="utf-8", newline="")
    backend = RtcBackend(None, standalone=True)
    backend.load(path)
    for state, want in enumerate(row["values"]):
        if state:
            backend.set_param("1.radius", 61.5 + state * 5)
            backend.set_param("1.thickness", 4.0 + state)
            backend.set_param("1.conic", -0.2 + state / 10)
            backend.set_param("1.par2", 1e-7 * (1 + state))
            backend.set_param("1.semi_diameter", 6.5 + state / 3)
            if column == "material":
                backend.set_param("1.material", ("N-F2", "N-SF5")[state - 1])
        actual = backend.get_param(f"3.{column}")
        if isinstance(want, str):
            assert actual == want
        else:
            assert actual == pytest.approx(want, abs=1e-9, rel=1e-12)
        if state == 1:
            backend.save_as(tmp_path / "rtc.zmx")
            backend = RtcBackend(tmp_path / "rtc.zmx", standalone=True)


def test_cell_order_and_second_update(tmp_path):
    row = _dependency("chain", tmp_path)
    backend = RtcBackend(tmp_path / "chain.zmx", standalone=True)
    for radius, immediate, repeated in row["states"]:
        backend.set_param("1.radius", radius)
        assert [backend.get_param(k) for k in row["keys"]] == pytest.approx(immediate, rel=1e-12)
        assert immediate == repeated


def _dependency(name, tmp_path):
    path = Path(__file__).parents[1] / "fixtures/rtc/optim/dependencies.json"
    row = json.loads(path.read_text(encoding="utf-8"))[name]
    (tmp_path / f"{name}.zmx").write_text(row["zmx"], encoding="utf-8", newline="")
    return row


def test_pickup_source_row_and_maximum_across_configurations(tmp_path):
    row = _dependency("config", tmp_path)
    backend = RtcBackend(tmp_path / "config.zmx", standalone=True)
    for source, config, want in row["states"]:
        backend.set_param("config.1.1", source)
        backend.select_configuration(config)
        assert [backend.get_param(k) for k in row["keys"]] == pytest.approx(want, abs=1e-9)
    backend.save_as(tmp_path / "back.zmx")
    backend = RtcBackend(tmp_path / "back.zmx", standalone=True)
    backend.select_configuration(2)
    assert backend.get_param("1.thickness") == pytest.approx(11.85)


def test_replacing_a_solve_and_refusing_a_cycle_are_atomic(tmp_path):
    from saos.protocol import SaosError

    row = _dependency("chain", tmp_path)
    backend = RtcBackend(tmp_path / "chain.zmx", standalone=True)
    before = [backend.get_param(k) for k in row["keys"]]
    with pytest.raises(SaosError):
        backend.set_solve(2, "thickness", {"type": "pickup", "surface": 3})
    assert [backend.get_param(k) for k in row["keys"]] == before
    backend.set_solve(2, "radius", {"type": "variable"})
    assert "2.curvature" in backend.variables()
    backend.set_param("2.radius", -40)
    assert backend.get_param("2.thickness") == pytest.approx(4.2)
    backend.set_solve(2, "thickness", {"type": "fixed"})
    backend.set_param("2.thickness", 7)
    assert backend.get_param("3.thickness") == pytest.approx(11.5)
    backend.set_solve(3, "radius", {"type": "f_number", "value": 6})
    assert backend.surfaces()[3]["solves"]["radius"] == "FNumber"
