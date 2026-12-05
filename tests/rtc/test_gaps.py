import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "gaps"


@pytest.mark.parametrize("name", ["sequential", "iris", "folded", "reflective"])
def test_ray_emergence_relative_to_local_normal(name):
    backend = RtcBackend(DATA.parents[1] / "cases" / f"{name}.zmx", standalone=True)
    rows = json.loads((DATA / "ray-angles.json").read_bytes())[name]
    backend.merit_clear()
    backend.merit_add([{"type": "RAED", "int1": surface, "int2": wave, "data": xy, "weight": 1.}
                       for surface, wave, xy, _ in rows])
    expected = [r[-1] for r in rows]
    np.testing.assert_allclose([r["value"] for r in backend.merit_rows()], expected, atol=1e-9, rtol=1e-6)
    for surface, wave, xy, angle in rows:
        assert backend.operand("RAED", surface, wave, xy) == pytest.approx(angle, abs=1e-9, rel=1e-6)
