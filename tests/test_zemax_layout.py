from __future__ import annotations

import json
import math
import os
from pathlib import Path

import pytest

from saos import jobs
from saos.daemon import Daemon
from zemax_support import call

pytestmark = [
    pytest.mark.zemax,
    pytest.mark.skipif(os.environ.get("SAOS_RUN_ZEMAX") != "1", reason="需要真实 OpticStudio，设置 SAOS_RUN_ZEMAX=1"),
]

SAMPLE = Path.home() / "Documents/Zemax/Samples/Sequential/Objectives/Cooke 40 degree field.zmx"


@pytest.fixture
def daemon(saos_home, monkeypatch):
    monkeypatch.setenv("SAOS_BACKEND", "zos")
    from saos.backend.zos import ZosBackend

    backend = ZosBackend()
    d = Daemon(backend, backend.start())
    yield d
    d.pool.close()
    backend.close()


def test_rays_bend_inside_a_grin_lens_in_the_live_view(daemon, monkeypatch):
    from saos.backend.zos import _load_zosapi

    job = jobs.create_job("grin")
    assert call(daemon, "lens.import", job=job.id, src=str(SAMPLE), name="cooke.zmx")["ok"]
    assert call(daemon, "lens.load", job=job.id, file="cooke.zmx")["ok"]
    backend = daemon.backend
    row = backend.system.LDE.GetSurfaceAt(1)
    row.ChangeType(row.GetSurfaceTypeSettings(_load_zosapi(backend.root).Editors.LDE.SurfaceType.Gradient1))
    assert "Gradient" in str(row.TypeName)
    thickness = float(row.Thickness)
    for param, value in (("par2", 1.62), ("par3", -0.003)):
        assert call(daemon, "lens.set", job=job.id, surface=1, param=param, value=value)["ok"]
    view = json.loads((job.root / jobs.VIEW_FILE).read_text(encoding="utf-8"))
    assert view["ok"] and not view.get("errors", {}).get("grin"), view.get("errors")
    assert float(backend.system.LDE.GetSurfaceAt(1).Thickness) == thickness
    from saos.backend import zos

    monkeypatch.setattr(zos, "GRIN_SLICES", 1)
    plain = backend.viz_data(None, full=False)["layout"]["rays"]
    bent, checked = 0.0, 0
    for ray, ref in zip(view["layout"]["rays"], plain):
        if ray["px"] != 0 or abs(ray["py"]) != 1:
            continue
        pts, extra = ray["points"], len(ray["points"]) - len(ref["points"])
        assert extra >= 5, extra
        checked += 1
        a, inner, b = pts[0], pts[1:1 + extra], pts[1 + extra]
        assert a == ref["points"][0] and b == ref["points"][1]
        assert all(p[2] < q[2] for p, q in zip([a, *inner], [*inner, b]))
        for p in inner:
            t = (p[2] - a[2]) / (b[2] - a[2])
            bent = max(bent, math.hypot(p[0] - (a[0] + t * (b[0] - a[0])), p[1] - (a[1] + t * (b[1] - a[1]))))
    print(f"GRIN: {checked} rays checked, largest offset from the straight chord {bent:.4f} mm")
    assert checked >= 2 and bent > 0.01, (checked, bent)
