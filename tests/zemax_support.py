from __future__ import annotations

import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import yaml

from saos import demand, jobs
from saos.backend.zos import ZosBackend
from saos.daemon import Daemon

LINE = demand.QUESTION_LINE["zh"]


def call(daemon, op, **args):
    reply = daemon.handle({"op": op, "args": args})
    daemon.idle()
    return reply

TWO_GLASS = {
    "title": "two-glass sample (test fixture)",
    "aperture": {"type": "entrance_pupil_diameter", "value": 10.0},
    "fields": {"type": "angle", "y": [0.0, 5.0]},
    "wavelengths": {"um": [0.5876], "weights": [1.0], "primary": 1},
    "ray_aiming": "real",
    "object": {"thickness": "inf", "comment": "saos:object"},
    "surfaces": [
        {"radius": 50.0, "thickness": 5.0, "material": "N-BK7", "stop": True},
        {"radius": -50.0, "thickness": 2.0, "material": "", "stop": False},
        {"radius": -40.0, "thickness": 2.0, "material": "N-SF2", "stop": False},
        {"radius": -200.0, "thickness": 95.0, "material": "", "stop": False},
    ],
}
NOTES = {"surfaces": {"0": "object", "1": "lens front", "2": "lens back", "3": "second lens front", "4": "second lens back",
                      "5": "image"}, "assumptions": ["test sample"], "first_order": ["focal length as built"], "exploration": {"fixed_by_user": {"parts": "the test lens", "quote": "就用这个镜头"}}}
DEMAND = {"schema": 2,
          "constants": [{"id": "lens", "description": "the two-glass sample", "value": "two_glass", "source": "user"}],
          "variables": [{"id": "radii", "description": "radii and thicknesses are free"}],
          "objectives": [{"id": "length", "description": "total track", "check": {"operand": {"type": "TOTR"}}, "origin": "user",
                          "must": {"max": 100.0}, "scale": 5.0, "source": "user"}],
          "structure": {"mode": "prescribed", "reason": "测试样品的两片结构由用户指定"},
          "summary": f"用户要总长不超过 100 mm。{LINE}"}


def opticstudio_pids() -> set[int]:
    proc = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpticStudio.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True)
    pids = set()
    for line in proc.stdout.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[1].isdigit():
            pids.add(int(parts[1]))
    return pids


@contextmanager
def design_session(home: Path, monkeypatch, name: str = "accepted"):
    monkeypatch.setenv("SAOS_HOME", str(home))
    monkeypatch.setenv("SAOS_BACKEND", "zos")
    monkeypatch.setenv("SAOS_UI", "0")
    before = opticstudio_pids()
    backend = ZosBackend()
    daemon = None
    try:
        daemon = Daemon(backend, backend.start())
        job = jobs.create_job(name)
        assert call(daemon, "lens.build", job=job.id, prescription=TWO_GLASS, file="two_glass.zmx")["ok"]
        (job.root / "sources" / "demand.yaml").write_text(yaml.safe_dump(DEMAND, allow_unicode=True), encoding="utf-8")
        demand.confirm(job.root, "确认，开始吧")
        folder = call(daemon, "lens.describe", job=job.id, notes=NOTES)["result"]["folder"]
        assert call(daemon, "lens.approve", job=job.id, model=folder, quote="模型可以")["ok"]
        baseline = call(daemon, "round.record", job=job.id)
        assert baseline["ok"], baseline
        yield daemon, job, baseline["result"]["record"]
    finally:
        if daemon is not None:
            daemon.pool.close()
        backend.close()
        deadline = time.monotonic() + 30
        leftover = opticstudio_pids() - before
        while leftover and time.monotonic() < deadline:
            time.sleep(1)
            leftover = opticstudio_pids() - before
        assert not leftover, f"OpticStudio processes left behind by this test: {sorted(leftover)}"
