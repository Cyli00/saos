from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from saos import prescription
from record_truth import doublet

pytestmark = [
    pytest.mark.zemax,
    pytest.mark.skipif(os.environ.get("SAOS_RUN_ZEMAX") != "1", reason="需要真实 OpticStudio，设置 SAOS_RUN_ZEMAX=1"),
]

@pytest.fixture(scope="module")
def zos():
    from saos.backend.zos import ZosBackend

    backend = ZosBackend()
    backend.start()
    yield backend
    backend.close()


CASES = Path(__file__).parent / "fixtures" / "cases"


IN_DAEMON = '''
def on_worker(w, radius):
    fast = w.fast()
    fast.set({"2.radius": radius})
    fast.push(w)
    rtc = fast.spot([(0, 0), (0, 1), (0.3, -0.7)], wave=[1, 2, 3], grid=11)
    zos = w.spot([(0, 0), (0, 1), (0.3, -0.7)], wave=[1, 2, 3], grid=11)
    return {"built": fast.agreement, "rtc": [r["rms_radius"] for r in rtc], "zos": [r["rms_radius"] for r in zos]}

def run(ctx):
    fast = ctx.fast()
    rtc = fast.spot([(0, 0), (0, 1), (0.3, -0.7)], wave=[1, 2, 3], grid=11)
    zos = ctx.spot([(0, 0), (0, 1), (0.3, -0.7)], wave=[1, 2, 3], grid=11)
    mapped = ctx.map("on_worker", [-46.0, -43.0], workers=1)
    return {"built": fast.agreement, "rtc": [r["rms_radius"] for r in rtc], "zos": [r["rms_radius"] for r in zos],
            "mapped": mapped["results"], "errors": mapped["errors"]}
'''


def test_fast_copy_inside_the_daemon_and_on_a_worker(zos, saos_home, monkeypatch):
    from saos import jobs
    from saos.daemon import Daemon

    monkeypatch.setenv("SAOS_BACKEND", "zos")
    daemon = Daemon(zos, {})
    try:
        job = jobs.create_job("rtc")
        built = daemon.handle({"op": "lens.build", "args": {"job": job.id, "prescription": doublet(True), "file": "doublet.zmx"}})
        assert built["ok"], built
        out = daemon.handle({"op": "script.exec", "args": {"job": job.id, "name": "fast", "source": IN_DAEMON, "args": {}}})
        assert out["ok"], out
        r = out["result"]["result"]
        print(f"\n[daemon] built {r['built']}\n[daemon] rtc {r['rtc']}\n[daemon] zos {r['zos']}")
        assert r["rtc"] == pytest.approx(r["zos"], rel=1e-5) and r["errors"] == {}
        for item in r["mapped"]:
            print(f"[worker] built max_dx {item['built']['max_dx']:.2e}, rtc {item['rtc']}, zos {item['zos']}")
            assert item["rtc"] == pytest.approx(item["zos"], rel=1e-5)
    finally:
        daemon.pool.close()


def test_seidel_paraxial_and_distortion_operands_match_opticstudio(zos):
    from saos.backend.rtc import RtcBackend

    zos.load(CASES / "sequential.zmx")
    rtc = RtcBackend(CASES / "sequential.zmx", standalone=True)
    try:
        for wave in (1, 2, 3):
            mine, theirs = rtc.seidel(wave), zos.seidel(wave)
            assert [r["surface"] for r in mine["surfaces"]] == [r["surface"] for r in theirs["surfaces"]]
            for a, b in zip(mine["surfaces"], theirs["surfaces"]):
                for column in ("W040", "W131", "W222", "W220P", "W311"):
                    assert a[column] == pytest.approx(b[column], abs=1e-9), (wave, a["surface"], column)
            for column in ("W040", "W131", "W222", "W220P", "W311"):
                assert mine["totals"][column] == pytest.approx(theirs["totals"][column], abs=1e-9), (wave, column)
        for surface in (1, 2, 3, 4):
            for hy in (0.0, 0.6, 1.0):
                for py in (-1.0, -0.8, 0.0, 0.8, 1.0):
                    data = [0.0, hy, 0.0, py]
                    for operand in ("PARY", "PATY"):
                        assert rtc.operand(operand, surface, 2, data) == pytest.approx(
                            zos.operand(operand, surface, 2, data), abs=1e-9), (operand, surface, hy, py)
        for wave in (1, 2, 3):
            assert rtc.operand("DIST", 0, wave, []) == pytest.approx(zos.operand("DIST", 0, wave, []), abs=1e-9)
            assert rtc.operand("PETC", 0, wave, []) == pytest.approx(zos.operand("PETC", 0, wave, []), rel=1e-12)
    finally:
        rtc.close()


def test_wizard_reference_writes_the_operand_opticstudio_does(zos):
    from saos.backend.rtc import RtcBackend
    from saos.protocol import ErrorCode, SaosError

    pairs = [("Wavefront", "Centroid", "OPDX"), ("Wavefront", "Chief Ray", "OPDM"), ("Wavefront", "Unreferenced", "OPDC"),
             ("Spot Radius", "Centroid", "TRAC"), ("Spot Radius", "Chief Ray", "TRAR")]
    zos.load(CASES / "sequential.zmx")
    rtc = RtcBackend(CASES / "sequential.zmx", standalone=True)
    try:
        for data, reference, expected in pairs:
            zos.merit_clear()
            rtc.merit_clear()
            settings = {"data": data, "reference": reference, "rings": 3, "arms": 6}
            zos.merit_wizard(settings)
            rtc.merit_wizard(settings)
            assert {r["type"] for r in zos.merit_rows() if r["type"] not in ("DMFS", "BLNK")} == {expected}
            assert {r.type for r in rtc.merit if r.type not in ("DMFS", "BLNK")} == {expected}
        with pytest.raises(SaosError) as err:
            rtc.merit_wizard({"data": "Wavefront", "reference": "Mean", "rings": 3, "arms": 6})
        assert err.value.code == ErrorCode.BAD_ARGS
    finally:
        rtc.close()


@pytest.mark.parametrize("data, reference", [
    ("Wavefront", "Centroid"),
    ("Wavefront", "Chief Ray"), ("Wavefront", "Unreferenced"),
                                             ("Spot Radius", "Centroid"), ("Spot Radius", "Chief Ray")])
def test_opticstudio_wizard_rows_have_the_same_values_on_rtc(zos, tmp_path, data, reference):
    from saos.backend.rtc import RtcBackend

    zos.load(CASES / "sequential.zmx")
    zos.merit_clear()
    zos.merit_wizard({"data": data, "reference": reference, "rings": 3, "arms": 6})
    theirs = zos.merit_rows()
    saved = tmp_path / "wizard.zmx"
    zos.export_native(saved)
    rtc = RtcBackend(saved, standalone=True)
    try:
        mine = rtc.merit_rows()
        assert [(r["row"], r["type"]) for r in mine] == [(r["row"], r["type"]) for r in theirs]
        kinds = {r["type"] for r in theirs} - {"DMFS"}
        assert len(kinds) == 1
        for a, b in zip(mine, theirs):
            if a["type"] != "DMFS":
                assert a["value"] == pytest.approx(b["value"], abs=1e-8), (a["row"], a["type"])
        assert rtc.merit_value() == pytest.approx(zos.merit_value(), rel=1e-8)
    finally:
        rtc.close()


def test_a_prescription_rtc_cannot_build_is_built_on_opticstudio_and_stays_there(zos, saos_home, monkeypatch):
    from case_variants import base

    from saos import jobs
    from saos.backend.rtc import RtcBackend
    from saos.daemon import Daemon

    monkeypatch.setenv("SAOS_BACKEND", "auto")
    raw = base("reflective")
    raw["surfaces"][0]["type"] = "OddAsphere"
    rtc = RtcBackend(None, standalone=True)
    daemon = Daemon(rtc, rtc.identity(), start_zos=lambda: (zos, zos.identity()))
    try:
        job = jobs.create_job("odd-asphere-mirror")
        built = daemon.handle({"op": "lens.build", "args": {"job": job.id, "prescription": prescription.normalize(raw), "file": "refl.zmx"}})
        assert built["ok"], built
        switch = built["result"]["backend_switch"]
        assert switch["to"] == "zos" and "ODDASPHE mirror" in switch["reason"]
        effl = daemon.handle({"op": "lens.operand", "args": {"job": job.id, "type": "EFFL"}})
        assert effl["ok"], effl
        result = effl["result"]
        assert result["computed_by"]["backend"] == "zos" and result["trust"] == "measured"
        assert "ODDASPHE mirror" in result["backend_switch"]["stayed"]
    finally:
        daemon.pool.close()


@pytest.mark.parametrize("name", ["iris", "reflective"])
def test_the_semi_independent_operands_do_not_move_with_the_semi_diameters_on_opticstudio(zos, name):
    from saos.backend import rtc

    def values():
        n = zos.system.LDE.NumberOfSurfaces - 1
        calls = {"EFFL": (0, 0, []), "EXPP": (0, 0, []), "EXPD": (0, 0, []), "INDX": (1, 0, []), "SSAG": (1, 0, [1.0, 0.5]),
                 "SPHA": (0, 0, []), "COMA": (0, 0, []), "ASTI": (0, 0, []), "FCUR": (0, 0, []),
                 "REAY": (n, 0, [0, 1, 0, 1]), "REAX": (n, 0, [1, 0, 0.3, 0]), "REAC": (n, 0, [0, 1, 0, 0.5])}
        assert set(calls) | {"CONF"} == rtc.SEMI_INDEPENDENT
        return {op: zos.operand(op, *args) for op, args in calls.items()}

    zos.load(CASES / f"{name}.zmx")
    before = values()
    lde = zos.system.LDE
    floating = zos.zosapi().Editors.LDE.SurfaceApertureTypes.FloatingAperture
    for i in range(1, lde.NumberOfSurfaces - 1):
        row = lde.GetSurfaceAt(i)
        if not row.IsStop:
            row.SemiDiameter = float(row.SemiDiameter) * 0.5
            row.ApertureData.ChangeApertureTypeSettings(row.ApertureData.CreateApertureTypeSettings(floating))
    rim = zos.trace_batch(np.array([[1, 0, 1, 0, 1.0]]), lde.NumberOfSurfaces - 1)
    assert rim.error[0] == 0 and rim.vignette[0] != 0
    after = values()
    for op, value in before.items():
        assert after[op] == pytest.approx(value, rel=1e-12, abs=1e-12), op
