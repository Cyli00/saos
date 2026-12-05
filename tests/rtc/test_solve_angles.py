"""核对不同传播方向、面后介质和上下游拾取对曲率求解的影响。"""

import json
from pathlib import Path

import pytest

from rtc.material import catalog_dir
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError

TRUTH = json.loads((Path(__file__).parents[1] / "fixtures/rtc/optim/solve_angles.json").read_text(encoding="utf-8"))
pytestmark = pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")
SOLVES = {"MarginalRayAngle": "marginal_ray_angle", "ChiefRayAngle": "chief_ray_angle",
          "MarginalRayNormal": "marginal_ray_normal", "FNumber": "f_number"}


@pytest.mark.parametrize("row", TRUTH["records"], ids=lambda r: f"{r['case']}-{r['index']}-{r['kind']}" + ("-pickups" if r["pickups"] else ""))
def test_native_angle_solve_after_editing_the_lens(row, tmp_path):
    path = tmp_path / "angle.zmx"
    path.write_text(TRUTH["baseline"][row["case"]], encoding="utf-8", newline="")
    backend = RtcBackend(path, standalone=True)
    if row["pickups"]:
        backend.set_solve(7, "material", {"type": "pickup", "surface": 1})
        backend.set_solve(8, "radius", {"type": "pickup", "surface": 7, "scale": 0.5})
    spec = {"type": SOLVES[row["kind"]]}
    for key, value in row["args"].items():
        spec["value" if key == "FNumber" else "angle"] = value
    if row["case"] == "reflective" and row["index"] == 2 and row["kind"] == "ChiefRayAngle":
        initial = backend.get_param("2.curvature")
        assert abs(row["states"][2][0]) > 100 * abs(row["states"][1][0]) > 10000 * abs(row["states"][0][0])
        with pytest.raises(SaosError) as error:
            backend.set_solve(2, "radius", spec)
        assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED
        assert backend.get_param("2.curvature") == initial
        return
    backend.set_solve(row["index"], "radius", spec)
    for step, state in enumerate(row["states"]):
        if step:
            backend.set_param(*row["edits"][step - 1])
        for key, wanted in zip(row["keys"], state, strict=True):
            actual = backend.get_param(key)
            if isinstance(wanted, str):
                assert actual == wanted
            else:
                assert actual == pytest.approx(wanted, rel=1e-9, abs=1e-13)
