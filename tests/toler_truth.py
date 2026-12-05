"""用 OpticStudio 的公差向导、SAVE 和独立的像面光线记录扰动处方。"""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path

from rtc.zmx import decode_zmx_bytes

ROOT = Path(__file__).parent / "fixtures"
DEST = ROOT / "rtc" / "toler"
BASES = ("sequential", "iris", "folded", "reflective", "mixed", "non_sequential")
VARIANTS = ("sequential_mce", "sequential_asphere")
SOURCE = "OpticStudio 24.1.0 public ZOS-API"
ROW_FIELDS = ("Type", "Param1", "Param2", "Param3", "Min", "Max", "Nominal", "Comment",
              "DoNotAdjustDuringInverseTolerancing", "IgnoreThisOperandDuringTolerancing")
RAY_COLUMNS = ("wave", "hx", "hy", "px", "py", "error", "vignette", "x", "y", "z", "l", "m", "n")


def _value(v):
    if isinstance(v, float) and not math.isfinite(v):
        return str(v)
    return v if isinstance(v, (float, int, bool, str)) else str(v)


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        tmp = Path(directory) / "result.json"
        tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
        tmp.replace(path)


def _rows(ed):
    return [[_value(getattr(ed.GetOperandAt(i), key)) for key in ROW_FIELDS] for i in range(1, ed.NumberOfOperands + 1)]


def _ray_sample(zos):
    waves = zos.system.SystemData.Wavelengths
    points = [(w, hx, hy, px, py) for w in sorted({1, int(waves.NumberOfWavelengths)})
              for hx, hy in ((0., 0.), (.25, .65)) for px, py in ((0., 0.), (.24, -.42), (-.77, .19))]
    block = zos.trace_batch(points, int(zos.system.LDE.NumberOfSurfaces) - 1)
    signals = [getattr(block, k) for k in RAY_COLUMNS[5:]]
    return [[*p, *[float(t) if math.isfinite(t) else None for t in v]]
            for p, v in zip(points, zip(*signals, strict=True), strict=True)]


def _tol_lines(text):
    return [line for line in text.splitlines() if line.startswith("TOL ")]


def _settings(wizard):
    return {k: _value(getattr(wizard, k)) for k in dir(wizard)
            if k.startswith(("Is", "Surface", "Element", "Start", "Stop", "Test", "Index"))
            and not callable(getattr(wizard, k))}


def _wizard(zos, base, directory):
    seq = str(zos.system.Mode) == "Sequential"
    d = {"source": SOURCE, "base": base, "mode": str(zos.system.Mode), "row_columns": ROW_FIELDS, "runs": {}}
    initial = directory / "base.zmx"
    zos.system.SaveAs(str(initial))
    sets = ("default", "restricted", "zernike") if seq else ("default",)
    for name in sets:
        zos.load(initial)
        ed = zos.system.TDE
        w = (ed.SEQToleranceWizard if seq else ed.NSCToleranceWizard).ToleranceSettings
        w.CommonSettings.ResetSettings()
        if name == "restricted":
            w.IsFocusCompensationUsed = False
            w.IsIndexUsed = w.IsIndexAbbePercentageUsed = False
            w.StartAtSurface = 2
            w.StopAtSurface = min(3, int(zos.system.LDE.NumberOfSurfaces) - 1)
            w.SurfaceRadiusUnitType = zos.zosapi().Wizards.DefaultAndFringes.Fringes
            w.SurfaceTiltXUnitType = zos.zosapi().Wizards.DefaultAndDegrees.Degrees
            w.TestWavelength = .543
            w.SurfaceRadiusFringes = 2.75
        if name == "zernike":
            w.IsSurfaceSandAIrregularityUsed = False
            w.IsSurfaceZernikeIrregularityUsed = True
        settings = _settings(w)
        w.CommonSettings.Apply()
        path = directory / f"{name}.zmx"
        zos.system.SaveAs(str(path))
        d["runs"][name] = {"settings": settings, "rows": _rows(ed), "tol_lines": _tol_lines(decode_zmx_bytes(path.read_bytes()))}
        print(f"wizard {base} {name}: {ed.NumberOfOperands}", flush=True)
    _save(DEST / "wizard" / f"{base}.json", d)
    if base == "sequential":
        _flags(zos, directory)
        _wizard_variants(zos, directory)
        _focus_limits(zos, directory)


def _probes(base):
    if base == "sequential_mce":
        return [("TMCO_1", "TMCO", (1, 1, 0), -.08, .12), ("TMCO_2", "TMCO", (1, 2, 0), -.1, .15)]
    if base == "sequential_asphere":
        return [("TPAR", "TPAR", (1, 2, 0), -1e-6, 2e-6),
                ("TEXI", "TEXI", (1, 5, 5), -.12, .12), ("TEZI", "TEZI", (1, 5, 5), -.0001, .0001)]
    first, last = {"sequential": (1, 3), "iris": (3, 5), "folded": (5, 6), "reflective": (2, 3)}[base]
    delta = {"TRAD": .15, "TCUR": .00008, "TFRN": .6, "TCON": .03, "TSDX": .021, "TSDY": .025,
             "TSTX": .08, "TSTY": .07, "TIRX": .019, "TIRY": .023, "TIRR": .7, "TIND": .0007, "TABB": .4}
    ops = [(k, k, (first, 0, 0), -v, v) for k, v in delta.items()]
    ops += [("TTHI", "TTHI", (first, last, 0), -.02, .04), ("TTHI_single", "TTHI", (first, first, 0), -.02, .04)]
    ops += [(k, k, (first, last, 0), -.07, .09) for k in ("TEDX", "TEDY", "TETX", "TETY", "TETZ")]
    ops += [(k, k, (first, 5, 5), -v, v) for k, v in (("TEXI", .15), ("TEZI", .00015))]
    if base == "folded":
        ops.append(("TPAR", "TPAR", (2, 3, 0), -.02, .03))
    if base == "sequential":
        ops += [(k, k, (first, last, first), 0. if k == "TRLR" else -.01, .02) for k in ("TRLX", "TRLY", "TRLR")]
        ops += [("TRLX_last", "TRLX", (first, last, last), -.01, .02)]
    return ops


def _add(zos, index, kind, params, low=0., high=0.):
    ed = zos.system.TDE
    row = ed.GetOperandAt(index) if index <= ed.NumberOfOperands else ed.AddOperand()
    if not row.ChangeType(getattr(zos.zosapi().Editors.TDE.ToleranceOperandType, kind)):
        raise RuntimeError(f"cannot set row {index} to {kind}")
    for k, v in enumerate(params, 1):
        if getattr(row, f"IsParam{k}Used"):
            setattr(row, f"Param{k}", v)
    if row.IsMinUsed:
        row.Min = low
    if row.IsMaxUsed:
        row.Max = high
    return row


def _sensitivity_saves(zos):
    tool = zos.system.Tools.OpenTolerancing()
    try:
        e = zos.zosapi().Tools.Tolerancing
        tool.SetupMode = e.SetupModes.Sensitivity
        tool.SetupCore = 1
        tool.Criterion = e.Criterions.RMSSpotRadius
        tool.CriterionComp = getattr(e.CriterionComps, "None")
        tool.CriterionField = e.CriterionFields.UserDefined
        tool.NumberOfRuns = 0
        status = str(tool.RunAndWaitWithTimeout(90))
        if tool.IsRunning:
            tool.Cancel()
            raise TimeoutError(status)
        if not tool.Succeeded:
            raise RuntimeError(str(tool.ErrorMessage))
    finally:
        tool.Close()


def _perturb(zos, base, directory):
    probes = _probes(base)
    system = zos.system
    ed = system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    wizard = ed.SEQToleranceWizard.ToleranceSettings
    wizard.CommonSettings.ResetSettings()
    wizard.TestWavelength = .543
    wizard.CommonSettings.Apply()
    for i in range(ed.NumberOfOperands, 0, -1):
        if str(ed.GetOperandAt(i).Type) != "TWAV":
            ed.RemoveOperandAt(i)
    if ed.NumberOfOperands != 1 or str(ed.GetOperandAt(1).Type) != "TWAV":
        raise RuntimeError("tolerance wizard did not generate one test wavelength")
    _add(zos, 2, "SEED", (42, 0, 0))
    for i, (_, name, params, low, high) in enumerate(probes):
        _add(zos, 3 + 2 * i, name, params, low, high)
        _add(zos, 4 + 2 * i, "SAVE", (i + 1, 0, 0))
    nominal = directory / "nominal.zmx"
    system.SaveAs(str(nominal))
    d = {"source": SOURCE, "base": base, "criterion": "RMSSpotRadius", "compensation": "None", "row_columns": ROW_FIELDS,
         "zmx": decode_zmx_bytes(nominal.read_bytes()), "ray_columns": RAY_COLUMNS, "rows": _rows(ed),
         "nominal_rays": _ray_sample(zos), "operands": {}}
    twav = next(s for s in _tol_lines(d["zmx"]) if s.startswith("TOL TWAV"))
    if float(twav.split()[4]) != .543:
        raise RuntimeError(f"test wavelength was not saved: {twav}")
    _sensitivity_saves(zos)
    for n, (key, kind, params, low, high) in enumerate(probes, 1):
        entry = {"operand": kind, "params": params, "limits": (low, high)}
        for direction in ("min", "max"):
            path = directory / f"TSAV_{direction.upper()}_{n:04}.zmx"
            if path.exists():
                zos.load(path)
                entry[direction] = {"zmx": decode_zmx_bytes(path.read_bytes()), "rays": _ray_sample(zos)}
                if base == "sequential_mce":
                    config_rays = {}
                    for config in range(1, int(zos.system.MCE.NumberOfConfigurations) + 1):
                        zos.select_configuration(config)
                        config_rays[config] = _ray_sample(zos)
                    entry[direction]["configurations"] = config_rays
            else:
                entry[direction] = None
        d["operands"][key] = entry
        print(f"perturb {base} {key}: {int(entry['min'] is not None) + int(entry['max'] is not None)} saves", flush=True)
    _save(DEST / "perturb" / f"{base}.json", d)
    if base == "sequential":
        zos.load(ROOT / "cases" / "sequential.zmx")
        _nested(zos, directory)
        _group_layouts(zos, directory)
        _radius_percent(zos, directory)
        _irregularity_saves(zos, directory)
        _irregular_sensitivity_report(zos, directory)


def record(zos, names=()):
    """默认录四个顺序基模、两例其他模式的向导，及顺序镜头的扰动。"""
    groups = [k for k in names if k in ("wizard", "perturb")] or ["wizard", "perturb"]
    cases = [k for k in names if k not in groups] or (*BASES, *VARIANTS)
    for base in cases:
        if base not in (*BASES, *VARIANTS):
            raise ValueError(f"unknown tolerance case {base}")
        for group in groups:
            if (group == "wizard" and base in VARIANTS) or (group == "perturb" and base in ("mixed", "non_sequential")):
                continue
            with tempfile.TemporaryDirectory() as tmp:
                if base in VARIANTS:
                    from saos import prescription
                    raw = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
                    if base == "sequential_mce":
                        raw["configurations"] = [{"operand": "THIC", "params": [2], "values": [2., 4.]}]
                    else:
                        raw["surfaces"][0].update(type="EvenAspheric", params={"par2": 1e-7}, conic=-.2)
                    zos.build(prescription.normalize(raw))
                else:
                    zos.load(ROOT / "cases" / f"{base}.zmx")
                (_wizard if group == "wizard" else _perturb)(zos, base, Path(tmp))


def _flags(zos, directory):
    ed = zos.system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    modes = ("baseline", "comment", "color", "inverse", "ignore", "together", "off")
    for n, mode in enumerate(modes, 1):
        row = _add(zos, n, "TOFF" if mode == "off" else "TEXI", (1, 8, 4), -.3, .7)
        if mode in ("comment", "together"):
            row.Comment = "metrology zone"
        if mode in ("color", "together"):
            row.RowColor = zos.zosapi().Common.ZemaxColor.Color3
        if mode in ("inverse", "together"):
            row.DoNotAdjustDuringInverseTolerancing = True
        if mode in ("ignore", "together"):
            row.IgnoreThisOperandDuringTolerancing = True
    data = {"source": SOURCE, "modes": modes, "row_columns": (*ROW_FIELDS, "IsActive", "RowColor"),
            "rows": [r + [ed.GetOperandAt(i).IsActive, str(ed.GetOperandAt(i).RowColor)]
                     for i, r in enumerate(_rows(ed), 1)]}
    p = directory / "flags.zmx"
    zos.system.SaveAs(str(p))
    text = decode_zmx_bytes(p.read_bytes())
    data["tol_lines"] = _tol_lines(text)
    data["comment_lines"] = [line for line in text.splitlines() if "metrology" in line]
    data["native_rows"] = [line for line in text.splitlines() if line.startswith(("TOL ", "TCMM "))]
    _save(DEST / "wizard" / "flags.json", data)


def _nested(zos, directory):
    ed = zos.system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    _add(zos, 1, "SEED", (17, 0, 0))
    _add(zos, 2, "STAT", (1, 0, 0))
    _add(zos, 3, "TEDX", (1, 3, 0), -.023, .027)
    _add(zos, 4, "TETY", (1, 3, 0), -.056, .069)
    _add(zos, 5, "TETX", (1, 2, 0), -.013, .035)
    _add(zos, 6, "TEDY", (2, 2, 0), -.007, .012)
    nominal = directory / "nominal.zmx"
    zos.system.SaveAs(str(nominal))
    d = {"source": SOURCE, "base": "sequential", "nominal": decode_zmx_bytes(nominal.read_bytes()),
         "ray_columns": RAY_COLUMNS, "row_columns": ROW_FIELDS, "rows": _rows(ed), "draws": []}
    _monte_draws(zos, directory, d, 3)
    _save(DEST / "perturb" / "nested.json", d)


def _monte_draws(zos, directory, d, count):
    from toler_reports_truth import _monte_carlo, _run

    tool = zos.system.Tools.OpenTolerancing()
    try:
        e = zos.zosapi().Tools.Tolerancing
        tool.SetupCore = 1
        tool.SetupMode = e.SetupModes.SkipSensitivity
        tool.CriterionComp = getattr(e.CriterionComps, "None")
        tool.Criterion = e.Criterions.RMSSpotRadius
        tool.CriterionField = e.CriterionFields.UserDefined
        tool.NumberOfRuns = tool.NumberToSave = count
        tool.UseDataRetention = True
        tool.OpenDataViewer = False
        _run(tool, 90)
    finally:
        tool.Close()
    viewer = zos.system.Tools.OpenToleranceDataViewer()
    try:
        viewer.UseSystemTolerances()
        _run(viewer, 30)
        d["table"] = _monte_carlo(viewer.MonteCarloData)
    finally:
        viewer.Close()
    for i in range(1, count + 1):
        p = directory / f"MC_T{i:04}.zmx"
        zos.load(p)
        d["draws"].append({"zmx": decode_zmx_bytes(p.read_bytes()), "rays": _ray_sample(zos)})


def _focus_limits(zos, directory):
    samples = []
    threshold_lenses = {}
    boundaries = (1., 2., 2.5, 5., 10., 20., 25., 50., 100., 200., 250., 500., 1000.)
    targets = {5, 9, 11, 19, 21, 29, 39, 41, 49, 51, 59, 61, 69, 79, 81, 89, 99, 101,
               119, 139, 199, 201, 299, 499, 501, 999, 1001}
    targets.update(v * factor for v in boundaries for factor in (.99999, 1., 1.00001))
    for f in sorted(targets):
        zos.load(ROOT / "cases" / "sequential.zmx")
        msg = zos.system.LDE.RunTool_MakeFocal(float(f))
        if msg and msg.Text:
            raise RuntimeError(str(msg.Text))
        ed = zos.system.TDE
        wizard = ed.SEQToleranceWizard.ToleranceSettings
        wizard.CommonSettings.ResetSettings()
        wizard.CommonSettings.Apply()
        row = next(ed.GetOperandAt(i) for i in range(1, ed.NumberOfOperands + 1) if str(ed.GetOperandAt(i).Type) == "COMP")
        if f in boundaries:
            path = directory / "focus_limit.zmx"
            zos.system.SaveAs(str(path))
            threshold_lenses[str(f)] = decode_zmx_bytes(path.read_bytes())
        samples.append([f, zos.operand("EFFL", 0, 0, []), row.Min, row.Max,
                        zos.system.LDE.GetSurfaceAt(int(row.Param1)).Thickness])
    _save(DEST / "wizard" / "focus_limits.json",
          {"source": SOURCE, "base": "sequential", "columns": ["target_efl", "efl", "min", "max", "back_thickness"],
           "values": samples, "threshold_lenses": threshold_lenses})


def _wizard_variants(zos, directory):
    from saos import prescription

    result = {"source": SOURCE, "base": "sequential", "row_columns": ROW_FIELDS, "runs": {}}
    initial = (ROOT / "cases" / "sequential.json").read_text(encoding="utf-8")
    path = directory / "wizard_input.zmx"
    for variant in ("percent_asphere", "append", "at_row", "both_irregularities", "same_material", "last_surface"):
        raw = json.loads(initial)
        if variant == "percent_asphere":
            raw["surfaces"][0].update(type="EvenAspheric", conic=-.2)
        zos.build(prescription.normalize(raw))
        if variant == "same_material":
            lde = zos.system.LDE
            lde.GetSurfaceAt(2).Material = lde.GetSurfaceAt(1).Material
        ed = zos.system.TDE
        ed.RemoveOperandsAt(1, ed.NumberOfOperands)
        if variant in ("append", "at_row"):
            for i in range(1, 4):
                _add(zos, i, "TRAD", (i, 0, 0), -.14, .12)
        zos.system.SaveAs(str(path))
        nominal = decode_zmx_bytes(path.read_bytes())
        w = ed.SEQToleranceWizard.ToleranceSettings
        w.CommonSettings.ResetSettings()
        if variant in ("append", "at_row"):
            w.StartAt = -1 if variant == "append" else 2
        if variant in ("append", "at_row", "last_surface"):
            w.StartAtSurface = w.StopAtSurface = 3
        if variant == "percent_asphere":
            w.SurfaceRadiusUnitType = zos.zosapi().Wizards.DefaultAndFringes.Percent
            w.SurfaceRadiusPercent = 2.5
            w.SurfaceTiltXUnitType = zos.zosapi().Wizards.DefaultAndDegrees.Degrees
            w.SurfaceTiltXDegrees = .73
            w.IsSurfaceDecenterXUsed = w.IsElementDecenterXUsed = False
        if variant == "both_irregularities":
            w.IsSurfaceZernikeIrregularityUsed = True
        settings = _settings(w)
        w.CommonSettings.Apply()
        zos.system.SaveAs(str(path))
        result["runs"][variant] = {"settings": settings, "zmx_before": nominal, "rows": _rows(ed),
                                   "tol_lines": _tol_lines(decode_zmx_bytes(path.read_bytes()))}
    _save(DEST / "wizard" / "variants.json", result)


def _radius_percent(zos, directory):
    zos.load(ROOT / "cases" / "sequential.zmx")
    ed = zos.system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    _add(zos, 1, "TRAD", (2, 1, 0), -1.7, 2.5)
    _add(zos, 2, "SAVE", (37, 0, 0))
    path = directory / "radius.zmx"
    zos.system.SaveAs(str(path))
    output = {"source": SOURCE, "base": "sequential", "zmx": decode_zmx_bytes(path.read_bytes()),
              "ray_columns": RAY_COLUMNS, "nominal_radius": zos.system.LDE.GetSurfaceAt(2).Radius}
    _sensitivity_saves(zos)
    for end in ("MIN", "MAX"):
        path = directory / f"TSAV_{end}_0037.zmx"
        zos.load(path)
        output[end.lower()] = {"zmx": decode_zmx_bytes(path.read_bytes()), "rays": _ray_sample(zos),
                               "radius": zos.system.LDE.GetSurfaceAt(2).Radius}
    _save(DEST / "perturb" / "radius_percent.json", output)


def _irregularity_saves(zos, directory):
    three = (("TEXI", 5, 5, .2), ("TEZI", 5, 5, .0002), ("TIRR", 0, 0, .7))
    targets = {"TOROIDAL": (*three, ("TEZI", 16, 16, .0003), ("TEZI", 2, 2, .0004), ("TEZI", 6, 4, .00017)),
               "FZERNSAG": (*three, ("TEXI", 2, 2, .17), ("TEXI", 6, 4, .11)),
               "FZERNSAG_short": (("TEXI", 16, 16, .3),), "SZERNSAG": (three[1],), "BICONICZ": three,
               "IRREGULA": (three[2], ("TSDX", 0, 0, .021), ("TSDY", 0, 0, .023),
                            ("TSTX", 0, 0, .08), ("TSTY", 0, 0, .07), ("TIRX", 0, 0, .019), ("TIRY", 0, 0, .023))}
    result = {"source": SOURCE, "base": "sequential", "cases": {}, "ray_columns": RAY_COLUMNS}
    for kind, rows in targets.items():
        source = ROOT / "rtc" / "surfaces" / f"{kind.split('_')[0]}.json"
        text = json.loads(source.read_text(encoding="utf-8"))["zmx"]
        with tempfile.TemporaryDirectory(dir=directory) as temp:
            folder = Path(temp)
            p = folder / "nominal.zmx"
            if kind == "FZERNSAG_short":
                text = text.replace("PARM 0 1", "PARM 0 0", 1)
            p.write_text(text, encoding="utf-16")
            zos.load(p)
            if kind == "FZERNSAG_short":
                zos.system.LDE.GetSurfaceAt(1).GetSurfaceCell(zos.zosapi().Editors.LDE.SurfaceColumn.Par13).IntegerValue = 4
            ed = zos.system.TDE
            wizard = ed.SEQToleranceWizard.ToleranceSettings
            wizard.CommonSettings.ResetSettings()
            wizard.TestWavelength = .543
            wizard.CommonSettings.Apply()
            for i in range(ed.NumberOfOperands, 0, -1):
                if str(ed.GetOperandAt(i).Type) != "TWAV":
                    ed.RemoveOperandAt(i)
            for i, (op, high, low, value) in enumerate(rows):
                _add(zos, 2+2*i, op, (1, high, low), -value, value)
                _add(zos, 3+2*i, "SAVE", (i+1, 0, 0))
            zos.system.SaveAs(str(p))
            case = {"nominal": decode_zmx_bytes(p.read_bytes()), "operands": {}}
            _sensitivity_saves(zos)
            for i, (op, high, low, value) in enumerate(rows):
                pair = {"op": op, "int2": high, "int3": low, "maximum": value}
                for end in ("MIN", "MAX"):
                    saved = folder / f"TSAV_{end}_{i+1:04d}.zmx"
                    if saved.is_file():
                        zos.load(saved)
                        pair[end.lower()] = {"zmx": decode_zmx_bytes(saved.read_bytes()), "rays": _ray_sample(zos)}
                    else:
                        pair[end.lower()] = None
                case["operands"][f"{op}_{high}_{low}"] = pair
            if kind == "IRREGULA":
                case["monte"] = []
                for order in (("TSDX", "TIRR", "TIRX"), ("TIRX", "TIRR", "TSDX"), ("TSDX", "TSDX", "TSTX")):
                    zos.load(p)
                    for j in range(ed.NumberOfOperands, 0, -1):
                        if str(ed.GetOperandAt(j).Type) != "TWAV":
                            ed.RemoveOperandAt(j)
                    _add(zos, 2, "SEED", (7, 0, 0))
                    _add(zos, 3, "STAT", (1, 0, 0))
                    for j, op in enumerate(order, 4):
                        limit = {"TSDX": .021, "TIRR": .7, "TIRX": .019, "TSTX": .08}[op]
                        _add(zos, j, op, (1, 0, 0), -limit, limit)
                    zos.system.SaveAs(str(folder / "multi.zmx"))
                    sample = {"order": order, "draws": []}
                    _monte_draws(zos, folder, sample, 1)
                    case["monte"].append(sample)
            result["cases"][kind] = case
    _save(DEST / "perturb" / "irregularity_surfaces.json", result)


def _irregular_sensitivity_report(zos, directory):
    from saos.backend.zos import _read_text_export
    from toler_reports_truth import _run, _sensitivity

    original = json.loads((ROOT / "rtc" / "surfaces" / "IRREGULA.json").read_text())["zmx"]
    result = {"source": SOURCE, "base": "sequential", "runs": []}
    for op, low, high, save in (("TSDX", -.031, .022, True), ("TSDX", .011, .022, False),
                                ("TSDX", -.071, -.015, False), ("TIRY", -.031, .022, True),
                                ("TIRR", -.02, .04, True)):
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            folder = Path(tmp)
            path = folder / "irregular.zmx"
            path.write_text(original, encoding="utf-16")
            zos.load(path)
            ed = zos.system.TDE
            w = ed.SEQToleranceWizard.ToleranceSettings
            w.CommonSettings.ResetSettings()
            w.TestWavelength = .543
            w.CommonSettings.Apply()
            for j in range(ed.NumberOfOperands, 0, -1):
                if str(ed.GetOperandAt(j).Type) != "TWAV":
                    ed.RemoveOperandAt(j)
            _add(zos, 2, op, (1, 0, 0), low, high)
            if save:
                _add(zos, 3, "SAVE", (12, 0, 0))
            _add(zos, 4 if save else 3, "TRAD", (2, 0, 0), 0., 0.)
            zos.system.SaveAs(str(path))
            shot = {"op": op, "limits": [low, high], "save": save}
            tool = zos.system.Tools.OpenTolerancing()
            try:
                e = zos.zosapi().Tools.Tolerancing
                tool.Reset()
                tool.SetupCore = 1
                tool.SetupMode = e.SetupModes.Sensitivity
                tool.SetupCache = e.SetupCaches.RecomputeAll
                tool.CriterionComp = getattr(e.CriterionComps, "None")
                tool.Criterion = e.Criterions.RMSSpotRadius
                tool.CriterionSampling = 2
                tool.CriterionField = e.CriterionFields.UserDefined
                tool.NumberOfRuns = 0
                tool.UseDataRetention = tool.SaveTolDataFile = True
                tool.OpenDataViewer = False
                tool.OutputFile = "irreg.txt"
                tool.TolDataFile = "irregularity"
                _run(tool, 75)
                text = _read_text_export(folder / "irreg.txt")
                shot["report"] = "\n".join(s for s in text.splitlines() if not s.startswith(("File :", "Date :")))
            finally:
                tool.Close()
            viewer = zos.system.Tools.OpenToleranceDataViewer()
            try:
                viewer.UseSystemTolerances()
                try:
                    _run(viewer, 30)
                except RuntimeError as exc:
                    shot["viewer_error"] = str(exc)
                else:
                    shot["sensitivity"] = _sensitivity(viewer.SensitivityData)
            finally:
                viewer.Close()
            if save:
                shot["saved_merit"] = {}
                for end in ("MIN", "MAX"):
                    zos.load(folder / f"TSAV_{end}_0012.zmx")
                    shot["saved_merit"][end] = zos.system.MFE.CalculateMeritFunction()
            result["runs"].append(shot)
    _save(DEST / "perturb" / "irregular_sensitivity.json", result)


def _group_layouts(zos, directory):
    from rtc.zmx import parse_text

    result = {"source": SOURCE, "base": "sequential", "ray_columns": RAY_COLUMNS, "cases": {}}
    groups = {"shared_end": [("TETY", 1, 3), ("TETX", 2, 3)],
              "shared_start": [("TETX", 1, 3), ("TETY", 1, 2)],
              "single": [("TETY", 2, 2)], "single_inside": [("TETY", 1, 3), ("TETX", 2, 2)]}

    def compact(text, rays):
        lens = parse_text(text)
        return {"surfaces": [{"surface": s.index, "type": s.type, "comment": s.comment,
                              "thickness": _value(s.thickness), "glass": s.glass, "params": s.params,
                              "solves": {col: solve.native for col, solve in s.solves.items()},
                              "hide": s.raw.get("HIDE"), "slab": s.raw.get("SLAB")}
                             for s in lens.surfaces], "rays": rays}

    for key, entries in groups.items():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            folder = Path(tmp)
            zos.load(ROOT / "cases" / "sequential.zmx")
            ed = zos.system.TDE
            ed.RemoveOperandsAt(1, ed.NumberOfOperands)
            _add(zos, 1, "SEED", (17, 0, 0))
            _add(zos, 2, "STAT", (1, 0, 0))
            for i, (op, first, last) in enumerate(entries):
                _add(zos, 3 + i, op, (first, last, 0), -.056, .069)
            if key == "single":
                _add(zos, 4, "SAVE", (1, 0, 0))
            nominal = folder / "nominal.zmx"
            zos.system.SaveAs(str(nominal))
            shot = {"entries": entries, "draws": []}
            _monte_draws(zos, folder, shot, 1)
            sample = shot["draws"][0]
            shot["sample"] = compact(sample["zmx"], sample["rays"])
            shot["values"] = shot.pop("table")["samples"][0][1:]
            del shot["draws"]
            if key == "single":
                zos.load(nominal)
                _sensitivity_saves(zos)
                path = folder / "TSAV_MAX_0001.zmx"
                zos.load(path)
                shot["sensitivity_max"] = compact(decode_zmx_bytes(path.read_bytes()), _ray_sample(zos))
            result["cases"][key] = shot
    _save(DEST / "perturb" / "element_layouts.json", result)
