from __future__ import annotations

import json

import pytest
import yaml

from pathlib import Path

from saos import config, demand, jobs, ledger, prescription
from saos.backend import rtc
from saos.backend.rtc import RtcBackend
from saos.daemon import Daemon
from saos.protocol import ErrorCode, SaosError, trust

CASES = Path(__file__).parent / "fixtures" / "cases"

CLEAN = {"title": "clean singlet", "aperture": {"type": "entrance_pupil_diameter", "value": 10},
         "fields": {"type": "angle", "y": [0, 3]}, "wavelengths": {"um": [0.5876]}, "ray_aiming": "off",
         "object": {"thickness": "inf"},
         "surfaces": [{"radius": 50, "thickness": 5, "material": {"model": {"nd": 1.5168, "vd": 64.17}}, "stop": True, "semi_diameter": 6},
                      {"radius": -50, "thickness": 47, "semi_diameter": 6}],
         "image": {"semi_diameter": 5}}
REAY = {"type": "REAY", "int1": 2, "int2": 1, "data": [0, 1, 0, 1]}
DIST = {"type": "DIST"}
MEMO_SCRIPT = "def run(ctx):\n    return ctx.memo('distortion', lambda: ctx.op('DIST'))\n"


def call(daemon, op, **args):
    return daemon.handle({"op": op, "args": args})


def _rtc_job(raw=CLEAN):
    rtc = RtcBackend(None, standalone=True)
    daemon = Daemon(rtc, rtc.identity())
    job = jobs.create_job("trust")
    reply = call(daemon, "lens.build", job=job.id, prescription=prescription.normalize(raw), file="a.zmx")
    assert reply["ok"], reply
    return daemon, job


def _bounded(item_id, check):
    return {"id": item_id, "description": item_id, "check": check, "goal": {"max": 1e6}, "source": "user"}


def test_a_command_result_says_how_far_its_number_can_be_trusted(saos_home):
    daemon, job = _rtc_job()
    ray = call(daemon, "lens.operand", job=job.id, **REAY)["result"]
    assert ray["trust"] == "reconciled" and ray["computed_by"]["operands_unverified"] == []
    focal = call(daemon, "lens.operand", job=job.id, **DIST)["result"]
    assert focal["trust"] == "unreconciled" and focal["computed_by"]["operands_unverified"] == ["DIST"]


def test_an_operand_used_by_one_request_does_not_mark_the_next(saos_home):
    daemon, job = _rtc_job()
    assert call(daemon, "lens.operand", job=job.id, **DIST)["ok"]
    source = "def run(ctx):\n    return ctx.op('REAY', 2, 1, 0, 1, 0, 1)\n"
    out = call(daemon, "script.exec", job=job.id, name="ray", source=source)["result"]
    assert out["trust"] == "reconciled" and out["computed_by"]["operands_unverified"] == []


AUTO_IMAGE = {k: v for k, v in CLEAN.items() if k != "image"}
EFFL = {"type": "EFFL"}


def test_an_operand_that_does_not_read_semi_diameters_keeps_its_grade_on_automatic_ones(saos_home, tmp_path):
    from saos import measure

    surfaces = [{**AUTO_IMAGE["surfaces"][0], "decenter_tilt": {"before": {"tilt_x": 1}, "after": "reverse"}}, *AUTO_IMAGE["surfaces"][1:]]
    daemon, job = _rtc_job({**AUTO_IMAGE, "surfaces": surfaces})
    for spec in (EFFL, REAY):
        out = call(daemon, "lens.operand", job=job.id, **spec)["result"]
        assert out["computed_by"]["unverified"] == [rtc.AUTO_SEMI] and out["computed_by"]["unverified_affecting"] == []
        assert out["trust"] == "reconciled", spec
    source = "def run(ctx):\n    return ctx.op('REAY', 2, 1, 0, 1, 0, 1)\n"
    assert call(daemon, "script.exec", job=job.id, name="ray", source=source)["result"]["trust"] == "unreconciled"
    lens = job.resolve_lens("a.zmx", must_exist=True)
    rows = measure.run(lens, [{"operand": EFFL}, {"metric": {"id": "min_gap", "params": {"front": 1}}}])["items"]
    assert rows[0]["trust"] == "reconciled" and rows[0]["unverified_affecting"] == []
    assert rows[1]["trust"] == "unreconciled" and "unverified_affecting" not in rows[1]


def test_paths_that_change_the_geometry_still_mark_every_number(saos_home, tmp_path):
    daemon, job = _rtc_job({**AUTO_IMAGE, "object": {"thickness": 200}, "ray_aiming": "real"})
    out = call(daemon, "lens.operand", job=job.id, **EFFL)["result"]
    assert out["trust"] == "unreconciled" and any("finite object" in p for p in out["computed_by"]["unverified_affecting"])
    backend = RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    backend.load(CASES / "sequential.zmx")
    backend.take_used()
    backend.operand("EFFL", 0, 0, [])
    provenance = backend.provenance(single=True)
    assert provenance["unverified_affecting"] == ["paraxial marginal ray height solves"]
    assert trust("rtc", provenance) == "unreconciled"
    backend = RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    backend.load(CASES / "iris.zmx")
    next(s for s in backend.lens.surfaces if s.is_stop).semi_fixed = False
    assert backend.affected_by({"EFFL"}) == [rtc.AUTO_SEMI]
    backend = RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    backend.load(CASES / "folded.zmx")
    assert backend.affected_by({"EFFL"}) == [] and backend.affected_by({"EFFL", "TOTR"}) == [rtc.AUTO_SEMI]


def _scaled_semi(name, k, floating=False):
    backend = RtcBackend(None, glass_dir=config.glass_dir(), standalone=True)
    backend.load(CASES / name)
    for s in backend.lens.surfaces[1:]:
        if not s.semi_fixed:
            s.semi_diameter *= k
            s.semi_fixed = True
        if floating and s is not backend.lens.surfaces[-1]:
            s.aperture_code = 10
    backend._systems.clear()
    return backend


@pytest.mark.parametrize("name", ["reflective.zmx", "iris.zmx", "sequential.zmx"])
def test_the_semi_independent_operands_do_not_move_when_the_semi_diameters_do(name):
    def values(backend):
        last = len(backend.lens.surfaces) - 1
        calls = {"EFFL": (0, 0, []), "EXPP": (0, 0, []), "EXPD": (0, 0, []), "INDX": (1, 0, []), "SSAG": (1, 0, [1.0, 0.5]),
                 "SPHA": (0, 0, []), "COMA": (0, 0, []), "ASTI": (0, 0, []), "FCUR": (0, 0, []),
                 "REAY": (last, 0, [0, 1, 0, 1]), "REAX": (last, 0, [1, 0, 0.3, 0]), "REAC": (last, 0, [0, 1, 0, 0.5])}
        assert set(calls) | {"CONF"} == rtc.SEMI_INDEPENDENT
        out = {}
        for op, args in calls.items():
            try:
                out[op] = backend.operand(op, *args)
            except SaosError as exc:
                assert exc.code == ErrorCode.BACKEND_UNSUPPORTED
                out[op] = "refused"
        return out

    base = _scaled_semi(name, 1.0)
    reference = values(base)
    assert rtc.AUTO_SEMI not in base.unverified() and list(reference.values()).count("refused") <= 4
    for k in (0.5, 1.5, 3.0):
        for floating in (False, True):
            backend = _scaled_semi(name, k, floating)
            assert any(a.semi_diameter != b.semi_diameter for a, b in zip(backend.lens.surfaces[1:], base.lens.surfaces[1:]))
            assert values(backend) == reference, (k, floating)


def test_each_check_item_is_graded_by_what_it_used(saos_home):
    daemon, job = _rtc_job()
    (job.root / "checks").mkdir(exist_ok=True)
    (job.root / "checks" / "focal.py").write_text(MEMO_SCRIPT, encoding="utf-8")
    data = {"schema": 2, "constants": [_bounded("ray", {"operand": REAY}), _bounded("focal", {"operand": DIST}),
                                       _bounded("memo_a", {"script": "checks/focal.py"}), _bounded("memo_b", {"script": "checks/focal.py"}),
                                       _bounded("mtf", {"operand": {"type": "MSWA"}})],
            "objectives": [{"id": "height", "description": "height", "check": {"operand": REAY}, "origin": "user",
                            "must": {"max": 1e6}, "scale": 1.0, "source": "user"}],
            "summary": "trust levels"}
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    demand._PREPARED.clear()
    reply = call(daemon, "demand.check", job=job.id)
    assert reply["ok"], reply
    result = reply["result"]
    items = {i["id"]: i for i in result["items"]}
    assert items["ray"]["trust"] == "reconciled" and "operands_unverified" not in items["ray"]
    assert items["focal"]["trust"] == "unreconciled" and items["focal"]["operands_unverified"] == ["DIST"]
    assert items["memo_a"]["trust"] == items["memo_b"]["trust"] == "unreconciled"
    assert items["memo_b"]["operands_unverified"] == ["DIST"]
    assert items["mtf"]["trust"] == "refused" and result["backend_unsupported"] == ["mtf"]
    assert result["trust"] == "unreconciled"
    assert result["environment"]["provenance"] == {"unverified": [], "operands_unverified": ["DIST"]}


def test_old_ledger_records_get_their_level_on_reading_and_the_file_stays(tmp_path):
    rows = [{"round": 1, "tier": "local", "shortfall": 1.0, "demand_sha": "d", "backend": "rtc",
             "provenance": {"unverified": [], "operands_unverified": []}},
            {"round": 2, "tier": "local", "shortfall": 0.8, "demand_sha": "d", "backend": "rtc"},
            {"round": 3, "tier": "local", "shortfall": 0.5, "demand_sha": "d"},
            {"round": 4, "tier": "confirm", "confirm_of": 1, "shortfall": 1.0, "demand_sha": "d", "backend": "zos", "agrees": True}]
    path = tmp_path / "ledger.jsonl"
    text = "".join(json.dumps(r) + "\n" for r in rows)
    path.write_text(text, encoding="utf-8")
    rounds = {r["round"]: r for r in ledger.load(path)}
    assert rounds[1]["trust"] == "measured" and rounds[1]["rtc"]["trust"] == "reconciled"
    assert rounds[2]["trust"] == "unreconciled" and rounds[3]["trust"] == "measured"
    assert path.read_text(encoding="utf-8") == text


def _clean_file(tmp_path):
    backend = RtcBackend(None, standalone=True)
    backend.build(prescription.normalize(CLEAN))
    path = tmp_path / "clean.zmx"
    backend.save_as(path)
    return path


def test_measure_grades_each_item_in_its_own_process_without_the_daemon(tmp_path):
    from saos import measure

    out = measure.run(_clean_file(tmp_path), [{"operand": REAY}, {"operand": DIST}, {"operand": {"type": "MSWA"}}])
    ray, distortion, mtf = out["items"]
    assert out["computed_by"]["unverified"] == [] and ray["trust"] == "reconciled"
    assert distortion["trust"] == "unreconciled" and distortion["operands_unverified"] == ["DIST"]
    assert mtf["trust"] == "refused" and mtf["value"] is None and "MSWA" in mtf["error"]
    with pytest.raises(SaosError) as err:
        measure.run(_clean_file(tmp_path), [{"script": "checks/x.py"}])
    assert err.value.code == ErrorCode.BAD_ARGS


def test_measure_runs_a_jobs_demand_checks_item_by_item(saos_home, tmp_path):
    from saos import measure

    job = jobs.create_job("measure")
    data = {"schema": 2, "constants": [], "objectives": [
        {"id": "height", "description": "height", "check": {"operand": REAY}, "origin": "user", "must": {"max": 1e6}, "scale": 1.0, "source": "user"},
        {"id": "length", "description": "length", "check": {"operand": {"type": "TOTR"}}, "origin": "user", "must": {"max": 1e6}, "scale": 1.0, "source": "user"}],
        "summary": "measure"}
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    demand._PREPARED.clear()
    rows = {r["id"]: r for r in measure.run(_clean_file(tmp_path), [], job_root=job.root, demand=True)["demand"]}
    assert rows["height"]["trust"] == "reconciled" and rows["length"]["trust"] == "reconciled"
    assert rows["length"]["value"] == pytest.approx(52.0)


def test_measure_and_the_daemon_give_the_same_numbers_for_the_same_lens(saos_home, tmp_path):
    from saos import measure

    daemon, job = _rtc_job()
    (job.root / "checks").mkdir(exist_ok=True)
    (job.root / "checks" / "focal.py").write_text(MEMO_SCRIPT, encoding="utf-8")
    spot = {"metric": {"id": "spot", "params": {"fields": [[0, 0], [0, 1]]}, "pick": "rms_radius"}}
    data = {"schema": 2, "constants": [_bounded("ray", {"operand": REAY}), _bounded("focal", {"operand": DIST}),
                                       _bounded("script", {"script": "checks/focal.py"}), _bounded("spot", spot),
                                       _bounded("efl", {"metric": {"id": "efl"}}), _bounded("mtf", {"operand": {"type": "MSWA"}})],
            "objectives": [{"id": "height", "description": "height", "check": {"operand": REAY}, "origin": "user",
                            "must": {"max": 1e6}, "scale": 1.0, "source": "user"}],
            "summary": "two paths"}
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    demand._PREPARED.clear()
    reply = call(daemon, "demand.check", job=job.id)
    assert reply["ok"], reply
    via_daemon = {i["id"]: i for i in reply["result"]["items"]}
    demand._PREPARED.clear()
    via_measure = {r["id"]: r for r in measure.run(job.resolve_lens("a.zmx", must_exist=True), [], job_root=job.root, demand=True)["demand"]}
    assert set(via_measure) == set(via_daemon) == {"ray", "focal", "script", "spot", "efl", "mtf", "height"}
    for item_id, row in via_measure.items():
        assert row["trust"] == via_daemon[item_id]["trust"], item_id
        assert row["value"] == via_daemon[item_id]["value"], item_id
    assert via_measure["spot"]["value"] is not None and via_measure["mtf"]["value"] is None


def test_spot_statistics_and_quick_focus_are_unreconciled_but_a_single_ray_trace_is_not(saos_home):
    daemon, job = _rtc_job()
    source = "def run(ctx):\n    return float(ctx.trace([[1, 0, 1, 0, 1]]).y[0])\n"
    traced = call(daemon, "script.exec", job=job.id, name="ray", source=source)["result"]
    assert traced["trust"] == "reconciled" and traced["computed_by"]["operands_unverified"] == []
    source = "def run(ctx):\n    return ctx.spot([(0, 0), (0, 1)])[0]['rms_radius']\n"
    spot = call(daemon, "script.exec", job=job.id, name="spot", source=source)["result"]
    assert spot["trust"] == "unreconciled" and spot["computed_by"]["operands_unverified"] == ["SPOT"]
    source = "def run(ctx):\n    return ctx.quick_focus()\n"
    focus = call(daemon, "script.exec", job=job.id, name="focus", source=source)["result"]
    assert focus["trust"] == "unreconciled" and focus["computed_by"]["operands_unverified"] == ["QUICK_FOCUS"]


def test_the_spot_metric_and_a_cached_spot_carry_the_mark_in_a_demand_check(saos_home):
    daemon, job = _rtc_job()
    (job.root / "checks").mkdir(exist_ok=True)
    cached = "def run(ctx):\n    return ctx.memo('spot', lambda: ctx.spot([(0, 0)]))[0]['rms_radius']\n"
    (job.root / "checks" / "spot.py").write_text(cached, encoding="utf-8")
    spot = {"metric": {"id": "spot", "params": {"fields": [[0, 0]]}, "pick": "rms_radius"}}
    data = {"schema": 2, "constants": [_bounded("ray", {"operand": REAY}), _bounded("metric", spot),
                                       _bounded("first", {"script": "checks/spot.py"}), _bounded("second", {"script": "checks/spot.py"})],
            "objectives": [{"id": "height", "description": "height", "check": {"operand": REAY}, "origin": "user",
                            "must": {"max": 1e6}, "scale": 1.0, "source": "user"}],
            "summary": "spot marks"}
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(data), encoding="utf-8")
    demand._PREPARED.clear()
    items = {i["id"]: i for i in call(daemon, "demand.check", job=job.id)["result"]["items"]}
    assert items["ray"]["trust"] == "reconciled"
    for item_id in ("metric", "first", "second"):
        assert items[item_id]["trust"] == "unreconciled" and items[item_id]["operands_unverified"] == ["SPOT"], item_id


def test_the_capability_table_lists_spot_and_quick_focus_as_unreconciled():
    from saos import capability

    measurements = capability.table()["rtc"]["measurements"]
    assert measurements["spot"] == {"status": "unreconciled"} and measurements["quick_focus"] == {"status": "unreconciled"}
