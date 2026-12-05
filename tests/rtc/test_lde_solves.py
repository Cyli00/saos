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
    backend.select_configuration(2)
    backend.save_as(tmp_path / "back.zmx")
    backend = RtcBackend(tmp_path / "back.zmx", standalone=True)
    assert backend.current_configuration() == 2
    assert backend.get_param("1.thickness") == pytest.approx(11.85)
    backend.select_configuration(1)
    backend.set_param("2.thickness", 7)
    backend.select_configuration(2)
    assert backend.get_param("1.thickness") == pytest.approx(5.85)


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


def test_config_pickups_follow_the_source_row_as_well_as_configuration(tmp_path):
    row = _dependency_from_fixture("config_pickups", tmp_path)
    backend = RtcBackend(tmp_path / "config_pickups.zmx", standalone=True)
    for config, want in row["states"]:
        backend.select_configuration(config)
        vals = [backend.get_param(f"1.{col}") for col in ("curvature", "conic", "par3", "semi_diameter", "material")]
        assert vals[:-1] == pytest.approx(want[:-1], rel=1e-12, abs=1e-14)
        assert vals[-1] == want[-1]
    backend.select_configuration(1)
    backend.set_param("2.material", "N-BK7")
    backend.select_configuration(2)
    assert backend.get_param("1.material") == backend.get_param("config.2.10") == "N-BK7"



def test_edit_on_an_rtc_copy_recomputes_a_native_pickup(tmp_path):
    _dependency("chain", tmp_path)
    backend = RtcBackend(tmp_path / "chain.zmx")
    backend.set_param("1.radius", 75.0)
    assert backend.get_param("2.radius") == pytest.approx(-62.5)
    assert backend.get_param("3.thickness") == pytest.approx(10.0)


def test_an_edit_with_no_solution_restores_its_source_and_dependents(tmp_path):
    from saos.protocol import SaosError

    p = tmp_path / "solved.zmx"
    p.write_text(PROBES["Radius.FNumber"]["zmx"], encoding="utf-8", newline="")
    backend = RtcBackend(p, standalone=True)
    before = backend.get_param("3.radius")
    with pytest.raises(SaosError):
        backend.set_param("2.material", "")
    assert backend.get_param("2.material") == "N-SF5"
    assert backend.get_param("3.radius") == before


def test_cross_operand_pickup_chain_updates_through_two_configurations(tmp_path):
    row = _dependency_from_fixture("cross_numeric", tmp_path)
    backend = RtcBackend(tmp_path / "cross_numeric.zmx", standalone=True)
    for value, want in row["states"]:
        backend.select_configuration(1)
        backend.set_param("1.thickness", value)
        backend.select_configuration(2)
        assert [backend.get_param(k) for k in ("2.conic", "3.thickness")] == pytest.approx(want)


def _dependency_from_fixture(name, tmp_path):
    path = Path(__file__).parents[1] / f"fixtures/rtc/optim/{name}.json"
    row = json.loads(path.read_text(encoding="utf-8"))
    (tmp_path / f"{name}.zmx").write_text(row["zmx"], encoding="utf-8", newline="")
    return row


@pytest.mark.parametrize("row", json.loads((Path(__file__).parents[1] / "fixtures/rtc/optim/solve_geometry.json").read_text(encoding="utf-8")),
                         ids=lambda row: row["case"] + "-" + row["key"] + "-" + row["solve"])
def test_geometry_solves_recompute_after_an_upstream_edit(row, tmp_path):
    path = tmp_path / "geometry.zmx"
    path.write_text(row["zmx"], encoding="utf-8", newline="")
    backend = RtcBackend(path, standalone=True)
    assert backend.get_param(row["key"]) == pytest.approx(row["before"], rel=1e-9, abs=1e-9)
    backend.set_param(*row["edit"])
    assert backend.get_param(row["key"]) == pytest.approx(row["after"], rel=1e-9, abs=1e-9)


@pytest.mark.parametrize("variant", ["sequential_break_0", "sequential_reverse"])
def test_posed_pickup_and_compensator_survive_reload(variant, tmp_path):
    import numpy as np

    from saos.protocol import ErrorCode, SaosError

    fixture = Path(__file__).parents[1] / f"fixtures/rtc/geometry/{variant}.json"
    recorded = json.loads(fixture.read_text(encoding="utf-8"))
    path = tmp_path / "posed.zmx"
    path.write_text(recorded["zmx"], encoding="utf-16", newline="")
    backend = RtcBackend(path, standalone=True)
    a, b, c = (backend.get_param(f"{i}.thickness") for i in (1, 2, 3))
    backend.set_solve(2, "thickness", {"type": "pickup", "surface": 1, "scale": 0.5, "offset": b - a / 2})
    backend.set_solve(3, "thickness", {"type": "compensator", "surface": 2, "sum": b + c})
    backend.set_param("1.thickness", a + 2)
    assert backend.get_param("2.thickness") == pytest.approx(b + 1)
    assert backend.get_param("3.thickness") == pytest.approx(c - 1)
    saved = tmp_path / "saved.zmx"
    backend.save_as(saved)
    backend.close()
    backend = RtcBackend(saved, standalone=True)
    for spec, message in [
        ({"type": "marginal_ray_height", "height": 0}, "tilted or decentered"),
        ({"type": "position", "surface": 1, "length": a + b + c}, "coordinate system"),
    ]:
        with pytest.raises(SaosError, match=message) as caught:
            backend.set_solve(3, "thickness", spec)
        assert caught.value.code == ErrorCode.BACKEND_UNSUPPORTED
    backend.set_param("1.thickness", a)
    assert backend.get_param("2.thickness") == pytest.approx(b)
    assert backend.get_param("3.thickness") == pytest.approx(c)
    for surface in recorded["surfaces"]:
        rotation, offset = backend.global_matrix(surface["index"])
        expected_rotation, expected_offset = surface["pose"]
        np.testing.assert_allclose(rotation.ravel(), expected_rotation, atol=1e-9, rtol=0)
        np.testing.assert_allclose(offset, expected_offset, atol=1e-9, rtol=0)
    backend.close()
