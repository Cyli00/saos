"""从 OpticStudio 24.1 的评价函数文件记录向导设置、完整行与评价值。"""

import json
import math
import tempfile
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos import prescription
from saos.backend.zos import _read_mf

ROOT = Path(__file__).parent / "fixtures"
DATA = ("Wavefront", "Spot Radius", "Spot X", "Spot Y", "Spot X + Y", "Angular Radius", "Angular X", "Angular Y", "Contrast")


def _settings(case):
    if case == "non_sequential":
        yield {"criterion": "Total Flux", "detector": 3}
        return
    yield {}
    yield {"data": "Spot Radius", "reference": "Chief Ray", "glass": [1.1, 8.5, .4], "air": [.25, 85.0, .15]}
    yield {"integration": "RA", "grid": 6, "data": "Spot Radius", "delete_vignetted": True}
    if case in ("iris", "reflective"):
        yield {"data": "Contrast"}
        yield {"data": "Spot Radius", "integration": "RA", "grid": 8, "assume_axial_symmetry": False}
    if case == "configurations":
        yield {"configuration": 2, "overall_weight": 2, "data": "Spot Y"}
    if case == "weighted":
        yield {"type": "PTV", "rings": 2, "arms": 8}
    if case != "sequential":
        return
    yield {"air": [1., 8., 0.3]}
    yield {"glass": [1., 9., 0.4]}
    yield {"obscuration": 0.3, "type": "PTV"}
    for kind in ("RMS", "PTV"):
        for data in DATA:
            for reference in ("Centroid", "Chief Ray", "Unreferenced") if data == "Wavefront" else ("Centroid", "Chief Ray"):
                base = {"type": kind, "data": data, "reference": reference}
                yield base
                yield {**base, "integration": "RA", "grid": 4}
    yield {"rings": 1, "arms": 8}
    yield {"rings": 4, "arms": 8}
    yield {"rings": 4, "arms": 10, "obscuration": .35, "overall_weight": 2.25}
    yield {"rings": 2, "arms": 8, "assume_axial_symmetry": False}
    yield {"grid": 4, "integration": "RA", "assume_axial_symmetry": False}
    yield {"start_at": 2, "overall_weight": 2.25}
    yield {"glass": [2.5, 4.1, 2.5], "air": [1.1, 85.0, .4], "overall_weight": 4.0}


def _apply(zos, case, settings):
    zos.merit_clear()
    if case == "non_sequential":
        zos.merit_wizard_nsc(settings)
        return
    if settings.get("start_at", 1) > 1:
        zos.merit_add([{"type": "CONS", "weight": 0, "target": 100}])
    w = zos.system.MFE.SEQOptimizationWizard

    def pick(attr, count, getter, value):
        names = [str(getattr(w, getter)(i)) for i in range(getattr(w, count))]
        setattr(w, attr, names.index(value))

    pick("Type", "NumberOfTypes", "GetTypeAt", settings.get("type", "RMS"))
    pick("Data", "NumberOfDataTypes", "GetDataTypeAt", settings.get("data", "Wavefront"))
    pick("Reference", "NumberOfReferences", "GetReferenceAt", settings.get("reference", "Centroid"))
    w.Ring, w.Arm = settings.get("rings", 3) - 1, (settings.get("arms", 6) - 6) // 2
    w.PupilIntegrationMethod = int(settings.get("integration") == "RA")
    w.Obscuration = settings.get("obscuration", 0.0)
    w.Grid = (settings.get("grid", 4) - 4) // 2
    w.OverallWeight = settings.get("overall_weight", 1.0)
    w.IsDeleteVignetteUsed = settings.get("delete_vignetted", False)
    w.Configuration = settings.get("configuration", 0)
    w.StartAt = settings.get("start_at", 1)
    w.IsAssumeAxialSymmetryUsed = settings.get("assume_axial_symmetry", True)
    for key in ("glass", "air"):
        name = key.title()
        setattr(w, "Is" + name + "Used", key in settings)
        for attr, val in zip(("Min", "Max", "Edge"), settings.get(key, ())):
            setattr(w, name + attr, val)
    w.Apply()


def record(zos):
    output = ROOT / "rtc" / "optim" / "wizard.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    pool, cases, variants = {}, {}, {}
    with tempfile.TemporaryDirectory() as temp:
        native = Path(temp) / "wizard.MF"
        for case in ("sequential", "iris", "reflective", "mixed", "non_sequential", "configurations", "weighted"):
            if case in ("configurations", "weighted"):
                p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
                if case == "configurations":
                    p["configurations"] = [{"operand": "THIC", "params": [1], "values": [4.0, 4.8]}]
                else:
                    p["fields"]["weights"] = [2., 1., 3.]
                    p["wavelengths"]["weights"] = [1., 2., 4.]
                zos.build(prescription.normalize(p))
                variant = Path(temp) / f"{case}.zmx"
                zos.export_native(variant)
                variants[case] = decode_zmx_bytes(variant.read_bytes())
            else:
                zos.load(ROOT / "cases" / f"{case}.zmx")
            cases[case] = records = []
            for settings in _settings(case):
                _apply(zos, case, settings)
                if case == "configurations":
                    # CalculateMeritFunction 会在首行插入 CONF 并截断末行；尾部加空行，保存后取回向导原来的全部行。
                    zos.system.MFE.AddOperand()
                merit = zos.merit_value()
                zos.system.MFE.SaveMeritFunction(str(native))
                lines = _read_mf(native)[1]
                if case == "configurations":
                    assert lines[0].startswith("CONF") and lines[1].startswith("DMFS")
                    assert lines[-1].strip() == "BLNK"
                    lines = lines[1:-1]
                rows, values = [], []
                for line in lines:
                    op, *fields = line.split()
                    if op == "BLNK":
                        key = line.strip()
                        value = None
                    else:
                        nums = [float(f) for f in fields]
                        key = (op, *nums[:10])
                        value = nums[10] if len(nums) > 10 and math.isfinite(nums[10]) else None
                    rows.append(pool.setdefault(key, len(pool)))
                    values.append(value)
                records.append({"settings": settings, "rows": rows, "values": values, "merit": merit if math.isfinite(merit) else None})
                print(case, settings, len(rows), merit, flush=True)
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix=".tmp", delete=False) as staging:
        temp = Path(staging.name)
    try:
        temp.write_text(json.dumps({"source": "OpticStudio 24.1 SEQ/NSC Optimization Wizard, SaveMeritFunction",
                                "rows": list(pool), "cases": cases, "variants": variants}, separators=(",", ":"), allow_nan=False), encoding="utf-8")
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
