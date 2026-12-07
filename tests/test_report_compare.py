from __future__ import annotations

import json

import pytest
import yaml

from saos import cli, demand, jobs, ledger, report
from saos.backend.fake import FakeBackend
from saos.daemon import Daemon
from saos.protocol import ErrorCode, SaosError

LINE = demand.QUESTION_LINE["zh"]
LENGTH = {
    "id": "length",
    "description": "total track",
    "check": {"operand": {"type": "TOTR"}},
    "origin": "user",
    "must": {"max": 95.0},
    "minimize": True,
    "ideal": 50.0,
    "scale": 5.0,
    "source": "user",
}
DEMAND = {
    "schema": 2,
    "constants": [{"id": "lens", "description": "the sample singlet", "value": "a.zmx", "source": "user"}],
    "variables": [{"id": "radii", "description": "both radii are free"}],
    "objectives": [LENGTH],
    "summary": f"用户要总长不超过 95 mm。{LINE}",
}
NOTES = {
    "surfaces": {"0": "object", "1": "lens front", "2": "lens back", "3": "image"},
    "assumptions": ["test"],
    "first_order": ["f = 50 mm"],
    "exploration": {"fixed_by_user": {"parts": "the test lens", "quote": "就用这个镜头"}},
}


def _two_round_job(saos_home, fake_lens_file):
    backend = FakeBackend()
    daemon = Daemon(backend, backend.start())
    job = jobs.create_job("cmp")
    daemon.handle({"op": "lens.import", "args": {"job": job.id, "src": str(fake_lens_file), "name": "a.zmx"}})
    daemon.handle({"op": "lens.load", "args": {"job": job.id, "file": "a.zmx"}})
    folder = daemon.handle({"op": "lens.describe", "args": {"job": job.id, "notes": NOTES}})["result"]["folder"]
    assert daemon.handle({"op": "lens.approve", "args": {"job": job.id, "model": folder, "quote": "模型可以"}})["ok"]
    (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(DEMAND, allow_unicode=True), encoding="utf-8")
    demand.confirm(job.root, "确认")

    assert daemon.handle({"op": "opt.vary", "args": {"job": job.id, "surfaces": [2], "param": "thickness", "on": False}})["ok"]

    # 第 0 轮：总长较长（未达标）
    res = daemon.handle({"op": "lens.set", "args": {"job": job.id, "surface": 2, "param": "thickness", "value": 98.0}})
    assert res["ok"], res
    res = daemon.handle({"op": "lens.save", "args": {"job": job.id, "verify": False}})
    assert res["ok"], res
    r0 = daemon.handle({"op": "round.record", "args": {"job": job.id, "viz": False}})
    assert r0["ok"], r0

    # 第 1 轮：缩短总长至 90（达标）
    res = daemon.handle({"op": "lens.set", "args": {"job": job.id, "surface": 2, "param": "thickness", "value": 85.0}})
    assert res["ok"], res
    res = daemon.handle({"op": "lens.save", "args": {"job": job.id, "verify": False}})
    assert res["ok"], res
    r1 = daemon.handle({"op": "round.record", "args": {"job": job.id, "tier": "local", "note": "r1", "viz": False}})
    assert r1["ok"], r1

    # 第 2 轮：进一步缩短至 88（达标且 G 更小）
    res = daemon.handle({"op": "lens.set", "args": {"job": job.id, "surface": 2, "param": "thickness", "value": 83.0}})
    assert res["ok"], res
    res = daemon.handle({"op": "lens.save", "args": {"job": job.id, "verify": False}})
    assert res["ok"], res
    r2 = daemon.handle({"op": "round.record", "args": {"job": job.id, "tier": "variables", "note": "r2", "viz": False}})
    assert r2["ok"], r2
    return daemon, job


def test_report_single_explicit_round_and_side_by_side_comparison(saos_home, fake_lens_file):
    _, job = _two_round_job(saos_home, fake_lens_file)

    single = report.write(job, lang="zh", rounds=[2])
    assert single["round"] == 2
    assert single["deliver"] == "rounds/r002.zmx"
    assert "compared_rounds" not in single

    both_zh = report.write(job, lang="zh", rounds=[1, 2])
    assert both_zh["round"] == 1
    assert both_zh["compared_rounds"] == [1, 2]
    html_zh = (job.root / "report" / "index.html").read_text(encoding="utf-8")
    assert "轮次并排比较（第 1 轮、第 2 轮）" in html_zh
    assert "rounds/r001.zmx" in html_zh and "rounds/r002.zmx" in html_zh
    assert "并排比较轮次" in html_zh

    both_en = report.write(job, lang="en", rounds=[2, 1])
    assert both_en["round"] == 2
    assert both_en["compared_rounds"] == [2, 1]
    html_en = (job.root / "report" / "index.html").read_text(encoding="utf-8")
    assert "Round comparison (Round 2, Round 1)" in html_en


def test_report_cli_rounds_flag_and_validation(saos_home, fake_lens_file, capsys):
    _, job = _two_round_job(saos_home, fake_lens_file)

    assert cli.main(["report", "--job", job.id, "--rounds", "1,2", "--lang", "en"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] and payload["result"]["round"] == 1 and payload["result"]["compared_rounds"] == [1, 2]

    with pytest.raises(SaosError) as exc:
        report.build(job, selected_rounds=[99])
    assert exc.value.code == ErrorCode.BAD_ARGS

    with pytest.raises(SaosError) as exc:
        report.build(job, selected_rounds=[1, 1])
    assert exc.value.code == ErrorCode.BAD_ARGS

    assert cli.main(["report", "--job", job.id, "--rounds", "bad"]) == 1
    err = json.loads(capsys.readouterr().out)
    assert not err["ok"] and err["error"]["code"] == ErrorCode.BAD_ARGS


def test_report_rounds_refuses_unconfirmed_rtc_round(saos_home, fake_lens_file):
    _, job = _two_round_job(saos_home, fake_lens_file)
    path = job.root / ledger.LEDGER_FILE
    rows = ledger.load(path, raw=True)
    rows[2]["backend"] = "rtc"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    with pytest.raises(SaosError) as exc:
        report.build(job, selected_rounds=[1, 2])
    assert exc.value.code == ErrorCode.BAD_ARGS
    assert "saos round --confirm --of 2" in exc.value.message
