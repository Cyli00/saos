"""从公开 ZOS-API 记录改变材料、折射方向和前一面之后的半径求解。"""

import json
import tempfile
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos import prescription

from optim_truth import ROOT, _install


def record(zos):
    cases = []
    for case, indices, key, value in (("reflective", (1, 2, 3, 4), "1.thickness", -292.0),
                                      ("iris", (7, 8), "1.thickness", 5.25),
                                      ("sequential", (2, 3), "1.thickness", 4.25)):
        for i in indices:
            for kind, args in (("MarginalRayAngle", {"Angle": -0.04}), ("FNumber", {"FNumber": 8}),
                               ("MarginalRayNormal", {}), ("ChiefRayAngle", {"Angle": 0.09})):
                cases.append((case, i, kind, args, [(key, value)], False))
    cases.append(("iris", 7, "MarginalRayAngle", {"Angle": -0.04}, [("1.material", "N-F2"), ("1.thickness", 5.25)], True))
    baseline, records = {}, []
    with tempfile.TemporaryDirectory() as directory:
        for case, i, kind, args, edits, pickups in cases:
            base = Path(directory) / f"{case}.zmx"
            if case not in baseline:
                p = json.loads((ROOT / "cases" / f"{case}.json").read_text(encoding="utf-8"))
                for surface in p["surfaces"]:
                    surface.pop("solves", None)
                zos.build(prescription.normalize(p))
                zos.export_native(base)
                baseline[case] = decode_zmx_bytes(base.read_bytes())
            zos.load(base)
            if pickups:
                _install(zos, 7, "Material", "SurfacePickup", {"Surface": 1})
                _install(zos, 8, "Radius", "SurfacePickup", {"Surface": 7, "ScaleFactor": 0.5})
            _install(zos, i, "Radius", kind, args)
            keys = [f"{i}.curvature"] if not pickups else ["7.material", "7.curvature", "8.curvature"]

            def read_cells():
                return [zos.get_param(key) for key in keys]

            states = [read_cells()]
            for key, value in edits:
                zos.set_param(key, value)
                states.append(read_cells())
            if case == "reflective" and i == 2 and kind == "ChiefRayAngle":
                zos.system.LDE.GetSurfaceAt(1).Comment = "update"
                states.append(read_cells())
            records.append(dict(case=case, index=i, kind=kind, args=args, keys=keys, states=states, edits=edits, pickups=pickups))
    target = ROOT / "rtc" / "optim" / "solve_angles.json"
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as out:
        temp = Path(out.name)
    try:
        with temp.open("w", encoding="utf-8") as stream:
            json.dump(dict(source="OpticStudio 24.1, LDE SetSolveData and edited cells", baseline=baseline, records=records), stream, allow_nan=False)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
