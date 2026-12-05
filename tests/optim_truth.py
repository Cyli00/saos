"""记录顺序双胶合变体上的 LDE 求解，逐次编辑上游单元格并回读。"""

import json
import tempfile
from datetime import date
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos import prescription

ROOT = Path(__file__).parent / "fixtures"
PICKUP = {"Surface": 1, "ScaleFactor": 0.8, "Offset": 0.3}
PROBES = {
    "Radius": {"SurfacePickup": PICKUP, "MarginalRayAngle": {"Angle": -0.05}, "ChiefRayAngle": {"Angle": 0.08},
               "MarginalRayNormal": {}, "ChiefRayNormal": {}, "Aplanatic": {}, "ElementPower": {"Power": 0.002},
               "CocentricSurface": {"AboutSurface": 1}, "CocentricRadius": {"WithSurface": 1}, "FNumber": {"FNumber": 6.0}},
    "Thickness": {"SurfacePickup": PICKUP, "MarginalRayHeight": {"Height": 0.2, "PupilZone": 0.7}, "ChiefRayHeight": {"Height": 0.2},
                  "EdgeThickness": {"Thickness": 2.0, "RadialHeight": 3.0}, "OpticalPathDifference": {"OPD": 0.25, "PupilZone": 0.7},
                  "Position": {"FromSurface": 1, "Length": 30.0}, "Compensator": {"RefSurface": 1, "Sum": 30.0},
                  "CenterOfCurvature": {"RefSurface": 1}, "PupilPosition": {}},
    "Conic": {"SurfacePickup": PICKUP}, "Par2": {"SurfacePickup": {**PICKUP, "Offset": 2e-7}},
    "SemiDiameter": {"SurfacePickup": PICKUP, "Maximum": {}}, "Material": {"SurfacePickup": {"Surface": 1}},
}


def _cell(zos, index, col):
    row = zos.system.LDE.GetSurfaceAt(index)
    if col.startswith("Par"):
        return row.GetSurfaceCell(getattr(zos.zosapi().Editors.LDE.SurfaceColumn, col))
    return getattr(row, col + "Cell")


def _install(zos, index, col, name, args):
    cell = _cell(zos, index, col)
    data = cell.CreateSolveType(getattr(zos.zosapi().Editors.SolveType, name))
    settings = getattr(data, "_S_" + name)
    for key, value in args.items():
        if key == "Offset" and not settings.SupportsOffset:
            continue
        setattr(settings, key, value)
    cell.SetSolveData(data)
    if str(cell.GetSolveData().Type) != name:
        raise RuntimeError(f"{col} {name}: {cell.GetSolveData().Type}")
    return cell


def record(zos):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    del p["surfaces"][2]["solves"]
    for i in (0, 2):
        p["surfaces"][i].update(type="EvenAspheric", params={"par2": 1e-7}, conic=-0.2)
    p["surfaces"][0]["semi_diameter"] = 6.5
    probes = {}
    with tempfile.TemporaryDirectory() as directory:
        base, saved = (Path(directory) / name for name in ("base.zmx", "solve.zmx"))
        zos.build(prescription.normalize(p))
        zos.export_native(base)
        for col, kinds in PROBES.items():
            for name, args in kinds.items():
                zos.load(base)
                if name == "Maximum":
                    zos.system.MCE.AddConfiguration(False)
                cell = _install(zos, 3, col, name, args)
                zos.export_native(saved)
                row = {"zmx": decode_zmx_bytes(saved.read_bytes()), "values": []}
                for state in (0, 1, 2):
                    if state:
                        zos.set_param("1.radius", 61.5 + state * 5)
                        zos.set_param("1.thickness", 4.0 + state)
                        zos.set_param("1.conic", -0.2 + state / 10)
                        zos.set_param("1.par2", 1e-7 * (1 + state))
                        zos.set_param("1.semi_diameter", 6.5 + state / 3)
                        if col == "Material":
                            zos.set_param("1.material", ("N-F2", "N-SF5")[state - 1])
                    row["values"].append(str(cell.Value) if col == "Material" else float(cell.DoubleValue))
                probes[f"{col}.{name}"] = row
    target = ROOT / "rtc" / "optim" / "solves.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "probes": probes}
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump(data, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)


def record_dependencies(zos):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    probes = {}
    with tempfile.TemporaryDirectory() as directory:
        saved = Path(directory) / "dependencies.zmx"
        p["surfaces"][2].update(type="EvenAspheric", params={"par2": 2e-7})
        p["surfaces"][2].pop("solves")
        zos.build(prescription.normalize(p))
        columns = zos.zosapi().Editors.LDE.SurfaceColumn
        _install(zos, 2, "Radius", "SurfacePickup", {"Surface": 1, "ScaleFactor": -1.2})
        _install(zos, 2, "Thickness", "SurfacePickup", {"Surface": 2, "Column": columns.Radius, "ScaleFactor": -0.08, "Offset": 1.0})
        _install(zos, 3, "Thickness", "SurfacePickup", {"Surface": 2, "ScaleFactor": 1.5, "Offset": 1.0})
        _install(zos, 3, "Par2", "SurfacePickup", {"Surface": 3, "Column": columns.Thickness, "ScaleFactor": 1e-8})
        _install(zos, 3, "Par3", "SurfacePickup", {"Surface": 3, "Column": columns.Par2, "ScaleFactor": -0.001})
        keys = ["2.radius", "2.thickness", "3.thickness", "3.par2", "3.par3"]
        zos.export_native(saved)
        row = {"zmx": decode_zmx_bytes(saved.read_bytes()), "keys": keys, "states": []}
        for value in (61.5, 75, 55):
            zos.set_param("1.radius", value)
            immediate = [zos.get_param(k) for k in keys]
            zos.system.UpdateStatus()
            row["states"].append([value, immediate, [zos.get_param(k) for k in keys]])
        probes["chain"] = row

        p["configurations"] = [{"operand": "THIC", "params": [2], "values": [2, 4]},
                               {"operand": "THIC", "params": [1], "values": [3, 8]}]
        zos.build(prescription.normalize(p))
        cell = zos.system.MCE.GetOperandAt(2).GetOperandCell(2)
        data = cell.CreateSolveType(zos.zosapi().Editors.SolveType.ConfigPickup)
        d = data._S_ConfigPickup
        d.Configuration, d.Operand, d.ScaleFactor, d.Offset = 1, 1, 0.75, 0.6
        cell.SetSolveData(data)
        _install(zos, 3, "SemiDiameter", "Maximum", {})
        _install(zos, 3, "Thickness", "Position", {"FromSurface": 1, "Length": 30.0})
        keys = ["1.thickness", "2.thickness", "3.thickness", "3.semi_diameter"]
        zos.select_configuration(1)
        zos.export_native(saved)
        row = {"zmx": decode_zmx_bytes(saved.read_bytes()), "keys": keys, "states": []}
        for value in (2, 15):
            zos.select_configuration(1)
            zos.set_param("2.thickness", value)
            for config in (1, 2, 1):
                zos.select_configuration(config)
                row["states"].append([value, config, [zos.get_param(k) for k in keys]])
        probes["config"] = row

    target = ROOT / "rtc" / "optim" / "dependencies.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump(probes, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)
