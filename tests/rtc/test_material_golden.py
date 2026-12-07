from __future__ import annotations

import json
from pathlib import Path

import pytest

from rtc.material import Catalog, Environment, GlassCatalog, Model, resolve

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "golden" / "material-indx"
CATALOGS = ["SCHOTT", "OHARA", "HOYA", "CDGM", "NHG", "MISC", "INFRARED", "BIREFRINGENT", "LZOS", "HIKARI",
            "MICRO_RESIST_TECHNOLOGY", "DOWSIL_MS"]


def test_material_layer_reproduces_recorded_opticstudio_indx():
    rows = [json.loads(line) for line in (GOLDEN / "indx.jsonl").read_text(encoding="utf-8").splitlines() if line]
    rows = [r for r in rows if not r.get("out_of_range")]
    assert len(rows) == 1677
    directory = GlassCatalog()
    media = {}
    worst = 0.0
    for row in rows:
        key = (row.get("catalog"), row.get("glass")) if "glass" in row else tuple(row["model"])
        if key not in media:
            spec = Catalog(row["glass"]) if "glass" in row else Model(*row["model"])
            media[key] = resolve(spec, directory, [row["catalog"]] if row.get("catalog") else CATALOGS)
        e = row["environment"]
        env = Environment(e["temperature"], e["pressure"], e["adjust_index"])
        assert media[key].path(env) == row["path"], row
        got = float(media[key].index(row["wavelength"], env))
        assert got == pytest.approx(row["indx"], rel=0, abs=1e-8), row
        worst = max(worst, abs(got - row["indx"]))
    print(f"\n{len(rows)} points, worst |rtc - INDX| = {worst:.1e}")
