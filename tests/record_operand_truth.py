"""从已安装的公开 ZOS-API 导出 MeritOperandType 枚举，并录制操作数真值。"""

import importlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from record_rays import _save
from saos import config

DEST = Path(__file__).parent / "fixtures" / "rtc" / "operands"
MODULES = {"math": "record_math_operands", "ray": "record_ray_operands", "ghost": "record_ghost_rows",
           "extra": "record_extra_operands", "state": "record_merit_state",
           "surface_modes": "record_merit_surface_modes", "huygens": "record_huygens_rows"}
NAMES = ("enum", "layouts", *MODULES)


def capture_operand(zos, rows, name, int1, int2, data):
    value = zos.operand(name, int1, int2, data)
    rows.append([name, int1, int2, list(data), value if math.isfinite(value) else None])


def record_enum():
    importlib.import_module("clr")
    import System
    from System.Reflection import Assembly

    sdk = Path(config.opticstudio_dir()) / "ZOSAPI_Interfaces.dll"
    assembly = Assembly.LoadFrom(str(sdk))
    enum_type = assembly.GetType("ZOSAPI.Editors.MFE.MeritOperandType", True)
    members = {str(name): int(System.Convert.ToInt32(System.Enum.Parse(enum_type, name)))
               for name in System.Enum.GetNames(enum_type)}
    result = {"type": str(enum_type.FullName), "assembly": str(assembly.FullName), "members": members}
    DEST.mkdir(parents=True, exist_ok=True)
    _save(DEST / "enum.json", result)
    print(f"[operands] {len(members)} public enum members", flush=True)


def record_layouts(zos):
    layouts = DEST / "layouts.json"
    baseline = json.loads((DEST / "coverage.json").read_bytes())["computed"]["db5d60c"]
    names = sorted(json.loads((DEST / "enum.json").read_bytes())["members"].keys() - set(baseline))
    api = zos.zosapi().Editors.MFE
    columns = [getattr(api.MeritColumn, f"Param{i}") for i in range(1, 9)]
    with TemporaryDirectory() as directory:
        path = Path(directory) / "layout.zmx"
        path.write_bytes((DEST.parents[1] / "cases" / "sequential.zmx").read_bytes())
        zos.load(path)
        mfe = zos.system.MFE
        result = {}
        for name in names:
            row = mfe.AddOperand()
            try:
                row.ChangeType(getattr(api.MeritOperandType, name))
                if str(row.Type) != name:
                    raise RuntimeError(f"Merit row {name} was reported as {row.Type}")
                cells = [row.GetOperandCell(column) for column in columns]
                result[name] = [
                    {"column": i, "header": str(cell.Header).strip(), "type": str(cell.DataType),
                     "default": str(cell.Value)} for i, cell in enumerate(cells, 1) if str(cell.Header).strip()
                ]
            finally:
                mfe.RemoveOperandAt(mfe.NumberOfOperands)
        _save(layouts, {"source": "OpticStudio 24.1 public MFE editor, fresh sequential lens row",
                        "operands": result})
    print(f"[operands] {len(result)} native merit layouts", flush=True)


def record(zos, names):
    for name in dict.fromkeys(names):
        if name == "layouts":
            record_layouts(zos)
        elif name in MODULES:
            importlib.import_module(MODULES[name]).record(zos)
        else:
            raise ValueError(f"unsupported native recording group {name!r}")
