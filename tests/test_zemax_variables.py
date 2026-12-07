from __future__ import annotations

import os

import pytest

from saos import glasscat
from saos.protocol import ErrorCode
from zemax_support import design_session

pytestmark = [
    pytest.mark.zemax,
    pytest.mark.skipif(os.environ.get("SAOS_RUN_ZEMAX") != "1", reason="需要真实 OpticStudio，设置 SAOS_RUN_ZEMAX=1"),
]

ASPHERE = """
def run(ctx):
    # 第 1 面改成偶次非球面，读出各参数列的表头
    lde = ctx.zosapi.Editors.LDE
    row = ctx.system.LDE.GetSurfaceAt(1)
    row.ChangeType(row.GetSurfaceTypeSettings(lde.SurfaceType.EvenAspheric))
    ctx.mark_dirty()
    return {n: str(row.GetSurfaceCell(getattr(lde.SurfaceColumn, f"Par{n}")).Header) for n in range(1, 4)}
"""

FOLD = """
def run(ctx):
    before = bool(ctx.system.IsNonAxial)
    lde = ctx.zosapi.Editors.LDE
    row = ctx.system.LDE.InsertNewSurfaceAt(1)
    row.ChangeType(row.GetSurfaceTypeSettings(lde.SurfaceType.CoordinateBreak))
    row.GetSurfaceCell(lde.SurfaceColumn.Par3).DoubleValue = 10.0
    ctx.mark_dirty()
    return {"before": before, "after": bool(ctx.system.IsNonAxial), "mode": str(ctx.system.Mode)}
"""

CATALOGS = """
def run(ctx):
    return [str(c) for c in ctx.system.SystemData.MaterialCatalogs.GetCatalogsInUse() if str(c)]
"""

MODEL = """
def run(ctx):
    m = ctx.system.LDE.GetSurfaceAt({surface}).MaterialCell.GetSolveData()._S_MaterialModel
    return {{'nd': m.IndexNd, 'vd': m.AbbeVd, 'vary': [m.VaryIndex, m.VaryAbbe]}}
"""


def ok(reply):
    assert reply["ok"], reply
    return reply["result"]


def script(daemon, job, source, name="probe", **args):
    return ok(daemon.handle({"op": "script.exec", "args": {"job": job.id, "name": name, "source": source, "args": args}}))["result"]


def test_variable_kinds_on_the_accepted_lens(tmp_path, monkeypatch):
    with design_session(tmp_path / "home", monkeypatch, "kinds") as (daemon, job, _):
        surfaces = ok(daemon.handle({"op": "lens.surfaces", "args": {"job": job.id}}))["surfaces"]
        glass = next(s for s in surfaces if s["material"] and s["index"] > 0)

        varied = ok(daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "mode": "model", "surfaces": [glass["index"]]}}))
        assert list(varied["solves"].values()) == ["MaterialModel"]
        model_src = MODEL.format(surface=glass["index"])
        model = script(daemon, job, model_src, "model")
        assert 1.4 < model["nd"] < 2.1 and 15 < model["vd"] < 100 and model["vary"] == [True, True], model
        ok(daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "surfaces": [glass["index"]], "on": False}}))
        fixed = script(daemon, job, model_src, "model_fixed")
        assert fixed["nd"] == pytest.approx(model["nd"]) and fixed["vary"] == [False, False]

        air = next(s for s in surfaces if not s["material"] and 0 < s["index"] < len(surfaces) - 1)
        before = script(daemon, job, CATALOGS, "catalogs")
        refused = daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "mode": "substitute", "surfaces": [air["index"]]}})
        assert refused["error"]["code"] == ErrorCode.BAD_ARGS
        assert script(daemon, job, CATALOGS, "catalogs") == before
        sub = ok(daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "mode": "substitute", "surfaces": [glass["index"]]}}))
        assert list(sub["solves"].values()) == ["MaterialSubstitute"]
        assert sub["outside_catalog"] == []
        if (glasscat.DEFAULT_GLASSCAT_DIR / "SAOS_CDGM_INPROD.AGF").is_file():
            assert sub["catalog"] == "SAOS_CDGM_INPROD" and "SAOS_CDGM_INPROD" in script(daemon, job, CATALOGS, "catalogs")
            other = next(s for s in surfaces if s["material"] and s["index"] > glass["index"])
            sub = ok(daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "mode": "substitute", "surfaces": [other["index"]]}}))
            assert sub["outside_catalog"] == [{"surface": other["index"], "material": other["material"]}] and "note" in sub, sub
        assert daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "material", "mode": "model", "surfaces": [air["index"]]}})["error"]["code"] \
            == ErrorCode.BAD_ARGS

        headers = script(daemon, job, ASPHERE, "asphere")
        assert set(headers) == {1, 2, 3}, headers
        set_ = ok(daemon.handle({"op": "lens.set", "args": {"job": job.id, "surface": 1, "param": "par2", "value": 1e-6}}))
        assert set_["after"] == pytest.approx(1e-6) and set_["before"] == 0.0
        assert ok(daemon.handle({"op": "opt.vary", "args": {"job": job.id, "param": "par2", "surfaces": [1]}}))["solves"] == {1: "Variable"}
        assert daemon.handle({"op": "lens.set", "args": {"job": job.id, "surface": 2, "param": "par2", "value": 1}})["error"]["code"] == ErrorCode.BAD_ARGS

        fold = script(daemon, job, FOLD, "fold")
        assert fold == {"before": False, "after": True, "mode": "Sequential"}, fold


WORK = """
def work(wctx, item):
    wctx.backend.set_surface(1, "radius", item["r"])
    return wctx.backend.operand("RSCE", 6, 0, [0.0, 1.0])
"""

ONE = """
def run(ctx):
    ctx.backend.set_surface(1, "radius", ctx.args["r"])
    value = ctx.backend.operand("RSCE", 6, 0, [0.0, 1.0])
    ctx.load(ctx.args["lens"])
    return value
"""

SCAN = """
def run(ctx):
    return ctx.map("explore/work.py:work", [{"r": r} for r in ctx.args["radii"]], workers=3)
"""


def test_parallel_matches_the_main_instance_on_the_accepted_lens(tmp_path, monkeypatch):
    with design_session(tmp_path / "home", monkeypatch, "parallel") as (daemon, job, _):
        lens = "two_glass.zmx"
        r0 = ok(daemon.handle({"op": "lens.surfaces", "args": {"job": job.id}}))["surfaces"][1]["radius"]
        radii = [r0 * (1 + 0.002 * k) for k in range(30)]
        explore = job.root / "explore"
        explore.mkdir(parents=True, exist_ok=True)
        (explore / "work.py").write_text(WORK, encoding="utf-8")
        res = script(daemon, job, SCAN, "scan", radii=radii)
        assert res["workers_available"] >= 1 and not res["errors"] and not res["not_run"]
        for k in (0, 17, 29):
            single = script(daemon, job, ONE, f"one{k}", r=radii[k], lens=lens)
            assert res["results"][k] == pytest.approx(single, rel=1e-12), (k, res["results"][k], single)
