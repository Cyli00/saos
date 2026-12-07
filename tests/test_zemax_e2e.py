from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from saos import jobs
from saos.protocol import ErrorCode
from zemax_support import call
from zemax_support import NOTES, design_session

pytestmark = [
    pytest.mark.zemax,
    pytest.mark.skipif(os.environ.get("SAOS_RUN_ZEMAX") != "1", reason="需要真实 OpticStudio，设置 SAOS_RUN_ZEMAX=1"),
]


def ok(reply):
    assert reply["ok"], reply
    return reply["result"]


def refused(reply, code):
    assert not reply["ok"] and reply["error"]["code"] == code, reply
    return reply["error"]["code"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_accepted_lens_io_errors_isolation_scripts_and_analyses(saos_home, monkeypatch):
    with design_session(saos_home, monkeypatch, "e2e-a") as (daemon, job_a, _):
        entry = job_a.root / "lenses" / "two_glass.zmx"
        assert entry.is_file()
        entry_hash = sha(entry)
        job_b = jobs.create_job("e2e-b")

        ok(call(daemon, "lens.import", job=job_a.id, src=str(entry), name="start.zmx"))
        ok(call(daemon, "lens.load", job=job_a.id, file="start.zmx"))

        info = ok(call(daemon, "lens.info", job=job_a.id))
        surfaces = ok(call(daemon, "lens.surfaces", job=job_a.id))["surfaces"]
        assert info["system"]["num_surfaces"] == len(surfaces) == 6
        r1 = surfaces[1]["radius"]
        effl_before = ok(call(daemon, "lens.operand", job=job_a.id, type="EFFL", int2=2))["value"]

        described = ok(call(daemon, "lens.describe", job=job_a.id, notes=NOTES, lang="en"))
        folder = job_a.root / described["folder"]
        assert (folder / "index.html").is_file()
        model = json.loads((folder / "model.json").read_text(encoding="utf-8"))["model"]
        glass = [s for s in model["surfaces"] if s["material_source"]["kind"] == "catalog"]
        assert {s["material_source"]["name"] for s in glass} == {"N-BK7", "N-SF2"}
        assert all(s["material_source"]["catalogs"] and min(s["n"]) > 1.4 for s in glass)
        assert all(isinstance(v, str) and (folder / v).is_file() for v in described["layout"].values()), described["layout"]

        new_r1 = round(r1 * 1.02, 6)
        changed = ok(call(daemon, "lens.set", job=job_a.id, surface=1, param="radius", value=new_r1))
        assert changed["after"] == pytest.approx(new_r1, rel=1e-12) and changed["dirty"] is True
        ok(call(daemon, "lens.set", job=job_a.id, surface=3, param="material", value="N-SK16"))
        effl_after = ok(call(daemon, "lens.operand", job=job_a.id, type="EFFL", int2=2))["value"]
        assert effl_after != pytest.approx(effl_before, rel=1e-9)

        refused(call(daemon, "lens.set", job=job_a.id, surface=3, param="material", value="NOTAGLASS"), ErrorCode.BAD_ARGS)
        refused(call(daemon, "lens.set", job=job_a.id, surface=99, param="radius", value=1), ErrorCode.BAD_ARGS)
        refused(call(daemon, "lens.operand", job=job_a.id, type="NOSUCHOP"), ErrorCode.BAD_ARGS)
        refused(call(daemon, "lens.load", job=job_a.id, file="missing.zmx"), ErrorCode.FILE_NOT_FOUND)

        refused(call(daemon, "lens.surfaces", job=job_b.id), ErrorCode.JOB_MISMATCH)
        refused(call(daemon, "lens.save", job=job_a.id, file=f"../../{job_b.id}/lenses/x.zmx"), ErrorCode.PATH_OUTSIDE_JOB)
        ok(call(daemon, "lens.import", job=job_b.id, src=str(entry), name="b.zmx"))
        refused(call(daemon, "lens.load", job=job_b.id, file="b.zmx"), ErrorCode.UNSAVED_CHANGES)
        refused(call(daemon, "shutdown"), ErrorCode.UNSAVED_CHANGES)

        saved = ok(call(daemon, "lens.save", job=job_a.id, file="r001.zmx"))
        assert saved["verified"] is True and saved["surfaces_checked"] == len(surfaces)
        ok(call(daemon, "lens.load", job=job_b.id, file="b.zmx"))
        ok(call(daemon, "lens.load", job=job_a.id, file="r001.zmx"))
        reloaded = ok(call(daemon, "lens.surfaces", job=job_a.id))["surfaces"]
        assert reloaded[1]["radius"] == pytest.approx(new_r1, rel=1e-12)
        assert reloaded[3]["material"] == "N-SK16"
        assert ok(call(daemon, "lens.operand", job=job_a.id, type="EFFL", int2=2))["value"] == pytest.approx(effl_after, rel=1e-12)

        probe = """
def run(ctx):
    lde = ctx.system.LDE
    standard = ctx.zosapi.Editors.LDE.SurfaceType.Standard
    return {'surfaces': int(lde.NumberOfSurfaces), 'standard': str(standard), 'lens': ctx.lens.name, 'k': ctx.args['k']}
"""
        ran = ok(call(daemon, "script.exec", job=job_a.id, name="probe", source=probe, args={"k": 2}))
        assert ran["result"] == {"surfaces": len(surfaces), "standard": "Standard", "lens": "r001.zmx", "k": 2}
        assert (job_a.root / ran["script"]).is_file()
        bad = "def run(ctx):\n    return ctx.system.LDE.GetSurfaceAt(999).Radius\n"
        refused(call(daemon, "script.exec", job=job_a.id, name="probe_bad", source=bad, args={}), ErrorCode.SCRIPT_ERROR)
        assert ok(call(daemon, "lens.info", job=job_a.id))["dirty"] is False

        mtf = ok(call(daemon, "lens.analysis", job=job_a.id, type="FftMtf", settings={"MaximumFrequency": "50", "Field": "all"}))
        assert mtf["series"] and all(len(s["x"]) > 10 for s in mtf["series"]) and mtf["settings"]["MaximumFrequency"].startswith("50")
        assert (job_a.root / mtf["file"]).is_file() and (job_a.root / mtf["text"]).is_file()
        spot = ok(call(daemon, "lens.analysis", job=job_a.id, type="StandardSpot"))
        assert spot["spot"]["rms_radius"][0][0] > 0
        wave = ok(call(daemon, "lens.analysis", job=job_a.id, type="WavefrontMap"))
        assert wave["grids"][0]["stats"] is not None and "values" not in wave["grids"][0]
        refused(call(daemon, "lens.analysis", job=job_a.id, type="FftMtf", settings={"Bogus": "1"}), ErrorCode.BAD_ARGS)
        assert "StandardSpot" in ok(call(daemon, "lens.analysis", job=job_a.id, list=True))["types"]
        assert ok(call(daemon, "lens.info", job=job_a.id))["dirty"] is False

        lenses_a = {p.name for p in (job_a.root / "lenses").glob("*.zmx")}
        lenses_b = sorted(p.name for p in (job_b.root / "lenses").glob("*.zmx"))
        assert {"start.zmx", "r001.zmx"} <= lenses_a and lenses_b == ["b.zmx"]
        assert sha(job_a.root / "lenses" / "start.zmx") == entry_hash
        assert sha(entry) == entry_hash

        log_ops = [json.loads(line)["op"] for line in (job_a.root / "log.jsonl").read_text(encoding="utf-8").splitlines()]
        assert "lens.save" in log_ops and "lens.build" in log_ops
