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


def record_config_pickups(zos):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["surfaces"][2].pop("solves")
    for s in p["surfaces"]:
        s.update(type="EvenAspheric", params={"par2": 2e-7})
    pairs = [("CRVT", [2], [1], [-0.025, -0.02], [0.018, 0.015]),
             ("CONN", [2], [1], [0.1, -0.2], [0.5, -0.4]),
             ("PRAM", [2, 2], [1, 3], [2e-7, 4e-7], [-1e-9, -2e-9]),
             ("SDIA", [2], [1], [6.5, 7], [6, 7]),
             ("GLSS", [2], [1], ["N-SF5", "N-F2"], ["N-BK7", "N-SK16"])]
    configs = []
    for op, src, dest, a, b in pairs:
        configs.extend([{"operand": op, "params": src, "values": a}, {"operand": op, "params": dest, "values": b}])
    p["configurations"] = configs
    zos.build(prescription.normalize(p))
    for i, (op, *_rest) in enumerate(pairs):
        row = zos.system.MCE.GetOperandAt(2*i + 2)
        cell = row.GetOperandCell(2)
        data = cell.CreateSolveType(zos.zosapi().Editors.SolveType.ConfigPickup)
        d = data._S_ConfigPickup
        d.Configuration, d.Operand = 1, 2*i + 1
        if op != "GLSS":
            d.ScaleFactor = 0.8
            d.Offset = 1e-8
        cell.SetSolveData(data)
        if str(cell.GetSolveData().Type) != "ConfigPickup":
            raise RuntimeError(f"cross-row {op} pickup refused")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "mce.zmx"
        zos.export_native(path)
        native = decode_zmx_bytes(path.read_bytes())
    states = []
    for config in [1, 2, 1, 2]:
        zos.select_configuration(config)
        states.append([config, [zos.get_param(k) for k in ("1.curvature", "1.conic", "1.par3", "1.semi_diameter", "1.material")]])
    target = ROOT / "rtc" / "optim" / "config_pickups.json"
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump({"zmx": native, "states": states}, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)


def record_geometry(zos):
    variants = [
        ("sequential", 3, "Thickness", "EdgeThickness", {"Thickness": 1.5}, {}, "1.radius", 79),
        ("sequential", 2, "Thickness", "EdgeThickness", {"Thickness": 1.5}, {}, "1.radius", 79),
        ("sequential", 2, "Thickness", "Position", {"FromSurface": 4, "Length": 90}, {}, "3.thickness", 75),
        ("sequential", 3, "Thickness", "MarginalRayHeight", {"Height": 0.1, "PupilZone": -0.65}, {}, "1.radius", 75),
        ("sequential", 3, "Thickness", "PupilPosition", {}, {"ray_aiming": "real"}, "1.radius", 72),
        ("sequential", 3, "Thickness", "PupilPosition", {}, {"object": {"thickness": 200}, "fields": {"type": "object_height", "y": [0, 2, 5]}},
         "1.radius", 72),
        ("iris", 8, "Thickness", "PupilPosition", {}, {}, "7.radius", 42),
        ("reflective", 3, "Radius", "MarginalRayAngle", {"Angle": -0.04}, {}, "1.radius", -790),
    ]
    probes = []
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "variant.zmx"
        for case, idx, col, name, args, changes, key, value in variants:
            p = json.loads((ROOT / "cases" / f"{case}.json").read_text(encoding="utf-8"))
            for surface in p["surfaces"]:
                surface.pop("solves", None)
            p.update(changes)
            zos.build(prescription.normalize(p))
            cell = _install(zos, idx, col, name, args)
            zos.export_native(path)
            row = {"case": case, "key": f"{idx}.{col.lower()}", "solve": name, "zmx": decode_zmx_bytes(path.read_bytes()),
                   "edit": [key, value], "before": float(cell.DoubleValue)}
            zos.set_param(key, value)
            row["after"] = float(cell.DoubleValue)
            probes.append(row)
    target = ROOT / "rtc" / "optim" / "solve_geometry.json"
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump(probes, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)


def record_diagnostics(zos):
    prescription_data = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    zos.build(prescription.normalize(prescription_data))
    rows = [{"type": "CTVA", "int1": 1, "target": 0.5, "weight": 2}, {"type": "CTVA", "int1": 2, "target": 1, "weight": 5},
            {"type": "CTVA", "int1": 3, "weight": 0}]
    zos.merit_clear()
    zos.merit_add(rows)
    result = {"input": rows, "merit": zos.merit_value(), "rows": zos.merit_rows()}
    target = ROOT / "rtc" / "optim" / "contributions.json"
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump(result, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)


def record_cross_numeric(zos):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["surfaces"][2].pop("solves")
    p["configurations"] = [{"operand": "THIC", "params": [1], "values": [3, 8]}, {"operand": "CONN", "params": [2], "values": [0, 0]},
                           {"operand": "THIC", "params": [3], "values": [50, 55]}]
    zos.build(prescription.normalize(p))
    for row, src in ((2, 1), (3, 2)):
        c = zos.system.MCE.GetOperandAt(row).GetOperandCell(2)
        data = c.CreateSolveType(zos.zosapi().Editors.SolveType.ConfigPickup)
        d = data._S_ConfigPickup
        d.Configuration, d.Operand, d.ScaleFactor, d.Offset = (1 if row == 2 else 2), src, 0.5, 1.5
        c.SetSolveData(data)
    with tempfile.TemporaryDirectory() as directory:
        saved = Path(directory) / "cross_numeric.zmx"
        zos.export_native(saved)
        native = decode_zmx_bytes(saved.read_bytes())
    states = []
    for source in (3, 4):
        zos.select_configuration(1)
        zos.set_param("1.thickness", source)
        zos.select_configuration(2)
        states.append([source, [zos.get_param(k) for k in ("2.conic", "3.thickness")]])
    target = ROOT / "rtc" / "optim" / "cross_numeric.json"
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as tmp:
        json.dump({"zmx": native, "states": states}, tmp, indent=1, allow_nan=False)
    Path(tmp.name).replace(target)
