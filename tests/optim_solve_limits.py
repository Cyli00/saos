"""记录边厚零高度、轴上出瞳以及各面 OPD 厚度解的原生镜头和读数。"""

import json
import math
import tempfile
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos import prescription

from optim_truth import ROOT, _install


def _variants():
    for clear, mechanical in ((4, 7), (5, 7), (4, 8)):
        yield ("sequential", 2, "EdgeThickness", {"Thickness": 1.5, "RadialHeight": 0},
               {2: {"semi_diameter": clear, "mech_semi_diameter": mechanical}, 3: {"semi_diameter": 3, "mech_semi_diameter": 6}},
               {}, ("3.radius", -110))
    for name, index, curves, edit in (("sequential", 3, {3: {"radius": -18}}, ("1.radius", 70)),
                                      ("iris", 8, {7: {"radius": 18}}, ("7.radius", 19)),
                                      ("reflective", 4, {}, ("1.radius", -810))):
        yield name, index, "PupilPosition", {}, curves, {"fields": {"type": "angle", "y": [0]}}, edit
    for name, last, edit in (("sequential", 3, ("1.radius", 62.0)), ("iris", 8, ("7.radius", 36.0)),
                             ("reflective", 4, ("1.radius", -805.0))):
        for index in ([1, 2, 3] if name == "sequential" else [last]):
            yield name, index, "OpticalPathDifference", {"OPD": 0.25, "PupilZone": 0.7}, {}, {}, edit
    for opd in (0.0, 0.25):
        yield "sequential", 3, "OpticalPathDifference", {"OPD": opd, "PupilZone": 0.0}, {}, {}, ("1.radius", 62.0)


def record(zos):
    records = []
    with tempfile.TemporaryDirectory() as directory:
        native = Path(directory) / "solve.zmx"
        for name, i, kind, args, surfaces, updates, edit in _variants():
            p = json.loads((ROOT / "cases" / f"{name}.json").read_text(encoding="utf-8"))
            p.update(updates)
            for index, surface in enumerate(p["surfaces"], 1):
                surface.pop("solves", None)
                surface.update(surfaces.get(index, {}))
            zos.build(prescription.normalize(p))
            cell = _install(zos, i, "Thickness", kind, args)
            zos.export_native(native)
            data = cell.GetSolveData()
            parameters = getattr(data, "_S_" + kind)
            values = {key: float(getattr(parameters, key)) for key in args}
            row = dict(case=name, index=i, kind=kind, args=args, accepted=values, zmx=decode_zmx_bytes(native.read_bytes()),
                       before=cell.DoubleValue, edit=list(edit))
            if kind == "OpticalPathDifference":
                row["image_opdc"] = zos.operand("OPDC", 0, 2, [0, 0, 0, args["PupilZone"]])
            zos.set_param(*edit)
            row["after"] = cell.DoubleValue
            for key in ("before", "after", "image_opdc"):
                if key in row and not math.isfinite(row[key]):
                    row[key] = str(row[key])
            records.append(row)
            print(name, i, kind, args, "accepted", values, row["before"], row["after"], flush=True)
    target = ROOT / "rtc" / "optim" / "solve_limits.json"
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_text(json.dumps(records, ensure_ascii=False, allow_nan=False, indent=1), encoding="utf-8")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
