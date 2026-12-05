"""经公开 ZOS-API 在原生镜头上记录 TOLR、制造良率向导与 HYLD。"""

from contextlib import ExitStack
from itertools import groupby
import json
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
        if "configuration_index" in profile:
            tool.CriterionConfigurationIndex = profile["configuration_index"]
        if "criterion_index" in profile:
            tool.CriterionIndex = profile["criterion_index"]
        tool.NumberOfRuns = 0
        tool.NumberToSave = 0
        tool.IsForceRayAimingUsed = False
        tool.IsOverlayGraphicsUsed = False
        if not tool.Save(str(path)):
            raise OSError(f"tolerance tool failed to save {path}")
        return _settings(tool)
    finally:
        tool.Close()


def _tolr(zos, fields, *, preceding_conf=None):
    zos.merit_clear()
    api = zos.zosapi().Editors.MFE
    if preceding_conf is not None:
        conf = zos.system.MFE.AddOperand()
        conf.ChangeType(api.MeritOperandType.CONF)
        conf.GetOperandCell(api.MeritColumn.Param1).IntegerValue = preceding_conf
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


def _install_top(zos, folder, configs, slots, number, profile):
    local = folder / f"TOLR{number:03d}.TOP"
    settings = _top(zos, local, profile)
    slot = configs / local.name
    with slot.open("xb") as fp:
        slots.callback(slot.unlink, missing_ok=True)
        fp.write(local.read_bytes())
    return settings


def _configurations(zos, folder, configs, slots):
    from saos import prescription

    data = {"source": "OpticStudio 24.1 ZOS-API", "profiles": {}, "calls": []}
    spec = json.loads((CASES / "sequential.json").read_bytes())
    spec["configurations"] = [{"operand": "THIC", "params": [2], "values": [2., 5.]}]
    zos.build(prescription.normalize(spec))
    w = zos.system.TDE.SEQToleranceWizard.ToleranceSettings
    w.CommonSettings.ResetSettings()
    w.CommonSettings.Apply()
    for number, profile in ((768, {"configuration_index": 0}), (769, {"configuration_index": 1}),
                            (770, {"criterion_index": 5}), (771, {"criterion_index": 4})):
        data["profiles"][number] = _install_top(zos, folder, configs, slots, number, profile)
    fields = lambda file, cfg: [(i, file, cfg) for i in range(3)]
    zos.select_configuration(1)
    _tolr(zos, fields(769, -2), preceding_conf=2)
    native = folder / "sequential_configurations.zmx"
    zos.export_native(native)
    zos.load(native)
    for number in (768, 769):
        for cfg, active, preceding in [(-2, 2, None), (-2, 1, 1), (-2, 1, 2), (-1, 1, None),
                                      (0, 1, None), (1, 1, None), (2, 1, None)]:
            zos.select_configuration(active)
            data["calls"].append({"current": active, "preceding_CONF": preceding,
                                  **_tolr(zos, fields(number, cfg), preceding_conf=preceding)})
    zos.load(CASES / "sequential.zmx")
    w = zos.system.TDE.SEQToleranceWizard.ToleranceSettings
    w.CommonSettings.ResetSettings()
    w.CommonSettings.Apply()
    data["geometric_mtf"] = _tolr(zos, fields(770, 1))
    zos.merit_clear()
    zos.merit_add([{"type": "EFFL", "params": [0, 2], "target": 75., "weight": 1.}])
    data["merit_criterion"] = {"nominal_merit": zos.merit_value(),
                               "direct_values": [zos.operand("TOLR", i, 771, [1]) for i in range(3)]}
    return data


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
            settings[number] = _install_top(zos, folder, configs, slots, number, profile)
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
        configurations = _configurations(zos, folder, configs, slots) if name == "sequential" else None
        with TemporaryDirectory(dir=DEST) as staging:
            for f in [*folder.glob("TOLR*.TOP"), *folder.glob(f"{name}_*.zmx")]:
                copy = Path(staging) / f.name
                copyfile(f, copy)
                copy.replace(DEST / f.name)
        if configurations is not None:
            _write(DEST / "configurations.json", configurations)
        _write(DEST / f"{name}.json", result)
