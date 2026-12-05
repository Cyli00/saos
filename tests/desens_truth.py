"""经公开 ZOS-API 在原生镜头上记录 TOLR、制造良率向导与 HYLD。"""

from contextlib import ExitStack
from itertools import groupby
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from rtc.zmx import decode_zmx_bytes
from toler_reports_truth import _settings, _write

CASES = Path(__file__).resolve().parent / "fixtures" / "cases"
DEST = CASES.parent / "rtc" / "desens"
NAMES = ("sequential", "iris")
PROFILES = {
    761: {},
    762: {"comp": "ParaxialFocus"},
    763: {"sampling": 4},
    764: {"criterion": "RMSSpotY"},
    765: {"change": "RSSDifference"},
    766: {"criterion": "RMSWavefront", "sampling": 3},
    767: {"field": "Y_Symmetric"},
}


def _top(zos, path, profile):
    api = zos.zosapi().Tools.Tolerancing
    tool = zos.system.Tools.OpenTolerancing()
    try:
        tool.Reset()
        tool.SetupMode = api.SetupModes.Sensitivity
        tool.SetupChange = getattr(api.SetupChanges, profile.get("change", "LinearDifference"))
        tool.SetupCache = api.SetupCaches.RecomputeAll
        tool.SetupCore = 1
        tool.Criterion = getattr(api.Criterions, profile.get("criterion", "RMSSpotRadius"))
        tool.CriterionComp = getattr(api.CriterionComps, profile.get("comp", "None"))
        tool.CriterionField = getattr(api.CriterionFields, profile.get("field", "UserDefined"))
        tool.CriterionSampling = profile.get("sampling", 2)
        tool.NumberOfRuns = 0
        tool.NumberToSave = 0
        tool.IsForceRayAimingUsed = False
        tool.IsOverlayGraphicsUsed = False
        if not tool.Save(str(path)):
            raise OSError(f"tolerance tool failed to save {path}")
        return _settings(tool)
    finally:
        tool.Close()


def _tolr(zos, fields):
    zos.merit_clear()
    api = zos.zosapi().Editors.MFE
    for data, number, config in fields:
        row = zos.system.MFE.AddOperand()
        row.ChangeType(api.MeritOperandType.TOLR)
        for j, value in enumerate((data, number, config), 1):
            row.GetOperandCell(getattr(api.MeritColumn, f"Param{j}")).IntegerValue = value
        row.Weight = 1.
    merit = zos.merit_value()
    return {"params": fields, "merit": merit, "values": [float(zos.system.MFE.GetOperandAt(j).Value)
            for j in range(1, zos.system.MFE.NumberOfOperands + 1) if str(zos.system.MFE.GetOperandAt(j).Type) == "TOLR"]}


def _yield(zos, folder):
    points = ((0., 0., 0., 0.), (0., 0., .61, -.27), (.1, .3, .35, .62), (0., .8, -.6, .44))
    waves = zos.system.SystemData.Wavelengths
    rows = []
    for surface in range(1, int(zos.surface_count())):
        for wave in sorted({0, 1, int(waves.NumberOfWavelengths)} | {2}):
            for p in points:
                rows.append([surface, wave, *p, *[zos.operand(op, surface, wave, list(p))
                            for op in ("HYLD", "RAID", "RAED")]])
    zos.merit_clear()
    wizard = zos.system.MFE.SEQOptimizationWizard2
    wizard.ResetSettings()
    if not wizard.IsHighManufacturingYieldAvailable:
        raise ValueError("OpticStudio does not expose high-yield optimization")
    wizard.OptimizeForManufacturingYield = True
    wizard.ManufacturingYieldWeight = .7
    wizard.Apply()
    native = folder / "wizard.zmx"
    zos.export_native(native)
    tokens = {str(zos.system.MFE.GetOperandAt(i).Type) for i in range(1, zos.system.MFE.NumberOfOperands + 1)} - {"BLNK"}
    lines = [line for line in decode_zmx_bytes(native.read_bytes()).splitlines() if line.split(" ", 1)[0] in tokens]
    result = [line for line in lines if line.startswith("HYLD ")]
    layout = [[op, len(list(group))] for op, group in groupby(line.split(" ", 1)[0] for line in lines)]
    if not result:
        raise ValueError("high-yield wizard produced no HYLD rows")
    return {"weight": .7, "wizard_rows": result, "nominal_rows": [line for line in lines if not line.startswith("HYLD ")],
            "layout": layout, "columns": ["surf", "wave", "hx", "hy", "px", "py",
            "HYLD", "RAID_deg", "RAED_deg"], "rays": rows}


def record(zos, name, directory):
    if name not in NAMES:
        raise ValueError(f"unknown desensitization fixture {name}")
    DEST.mkdir(parents=True, exist_ok=True)
    configs = Path(zos.app.ZemaxDataDir) / "Configs"
    stage = Path(directory).resolve()
    stage.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=stage) as tmp, ExitStack() as slots:
        folder = Path(tmp)
        zos.load(CASES / f"{name}.zmx")
        settings = {}
        for number, profile in PROFILES.items():
            filename = f"TOLR{number:03d}.TOP"
            local = folder / filename
            settings[number] = _top(zos, local, profile)
            slot = configs / filename
            with slot.open("xb") as fp:
                slots.callback(slot.unlink, missing_ok=True)
                fp.write(local.read_bytes())
        result = {"source": "OpticStudio 24.1 ZOS-API", "case": name, "profiles": settings, "variants": {}}
        for variant in ("nominal", "stress"):
            print(f"[desens/{name}/{variant}]", flush=True)
            zos.load(CASES / f"{name}.zmx")
            if variant == "stress":
                first = zos.system.LDE.GetSurfaceAt(1)
                first.Radius *= .82
            w = zos.system.TDE.SEQToleranceWizard.ToleranceSettings
            w.CommonSettings.ResetSettings()
            w.CommonSettings.Apply()
            data = {"tolerance_rows": int(zos.system.TDE.NumberOfOperands), "tolr": {}}
            result["variants"][variant] = data
            native = folder / f"{name}_{variant}.zmx"
            _tolr(zos, [(i, 761, 0) for i in range(3)])
            zos.export_native(native)
            zos.load(native)
            for number in PROFILES:
                data["tolr"][number] = _tolr(zos, [(i, number, 0) for i in range(3)])
            data["config"] = {cfg: _tolr(zos, [(i, 761, cfg) for i in range(3)]) for cfg in (-2, -1, 1)}
            data["mixed_files"] = [_tolr(zos, [(0, a, 0), (1, b, 0), (2, b, 0)])
                                   for a, b in ((761, 764), (764, 761))]
            data["yield"] = _yield(zos, folder)
        with TemporaryDirectory(dir=DEST) as staging:
            for f in [*folder.glob("TOLR*.TOP"), *folder.glob(f"{name}_*.zmx")]:
                copy = Path(staging) / f.name
                copyfile(f, copy)
                copy.replace(DEST / f.name)
        _write(DEST / f"{name}.json", result)
