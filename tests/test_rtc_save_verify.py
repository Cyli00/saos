from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from saos import jobs, prescription
from saos.backend.rtc import RtcBackend
from saos.daemon import Daemon
from saos.protocol import ErrorCode, SaosError

CASES = Path(__file__).parent / "fixtures" / "cases"


def _glasscat_ready() -> bool:
    from rtc.material import catalog_dir

    return any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]"))


needs_glass = pytest.mark.skipif(not _glasscat_ready(), reason="需要本机 Documents/Zemax/Glasscat/SCHOTT.AGF")


def _daemon_with_job(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("SAOS_HOME", str(tmp_path))
    job = jobs.create_job("saveverify")
    backend = RtcBackend(None, standalone=True)
    d = Daemon(backend, backend.start())
    return d, job, backend


def _build_model_lens(d: Daemon, job: jobs.Job):
    raw = json.loads((CASES / "sequential.json").read_text(encoding="utf-8"))
    raw.pop("catalogs", None)
    raw["surfaces"][0]["material"] = {"model": {"nd": 1.5168, "vd": 64.17}}
    raw["surfaces"][1]["material"] = {"model": {"nd": 1.67271, "vd": 32.25}}
    d.op_build({"job": job.id, "file": "start.zmx", "prescription": prescription.normalize(raw), "overwrite": True})


@needs_glass
def test_rtc_lens_save_verify_handles_memory_only_material_substitute(monkeypatch, tmp_path):
    d, job, backend = _daemon_with_job(monkeypatch, tmp_path)
    src = job.lenses_dir / "sph2.zmx"
    src.write_bytes((CASES / "sequential.zmx").read_bytes())
    d.op_load({"job": job.id, "file": "sph2.zmx"})
    backend.vary(1, "material", True, mode="substitute", catalog="SCHOTT")
    res = d.op_save({"job": job.id, "verify": True})
    assert res["verified"] is True
    assert any("substitute" in w for w in res.get("warnings", []))


def test_rtc_lens_save_verify_handles_floating_stop_semi_variable_and_comment_whitespace(monkeypatch, tmp_path):
    d, job, backend = _daemon_with_job(monkeypatch, tmp_path)
    _build_model_lens(d, job)
    backend.lens = replace(backend.lens, aperture_type="FLOA", aperture_value=0.0)
    backend._systems.clear()
    backend.vary(1, "semi_diameter", True)
    d.op_set({"job": job.id, "surface": 1, "param": "comment", "value": "  front element \n line2 "})
    res = d.op_save({"job": job.id, "file": "sph2.zmx", "overwrite": True, "verify": True})
    assert res["verified"] is True
    assert any("semi_diameter" in w for w in res.get("warnings", []))
    assert backend.surfaces()[1]["comment"] == "front element line2"


def test_rtc_lens_save_verify_still_catches_real_reload_mismatch(monkeypatch, tmp_path):
    d, job, backend = _daemon_with_job(monkeypatch, tmp_path)
    _build_model_lens(d, job)

    orig_load = backend.load

    def tampered_load(path):
        orig_load(path)
        backend.lens.surface(1).curvature += 0.01

    monkeypatch.setattr(backend, "load", tampered_load)
    with pytest.raises(SaosError) as exc:
        d.op_save({"job": job.id, "verify": True})
    assert exc.value.code == ErrorCode.VERIFY_FAILED
