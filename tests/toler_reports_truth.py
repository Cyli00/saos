"""经公开 ZOS-API 录制公差工具的原文、数据查看器双精度输出及所用 TDE 行。"""

import json
import math
import os
import tempfile
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos.backend.zos import _read_text_export


CASES = Path(__file__).parent / "fixtures" / "cases"
DEST = CASES.parent / "rtc" / "toler" / "reports"
NAMES = ("sequential", "iris", "folded")


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        p = Path(output.name)
        try:
            json.dump(data, output, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            output.write("\n")
        except BaseException:
            output.close()
            p.unlink(missing_ok=True)
            raise
    try:
        os.replace(p, path)
    finally:
        p.unlink(missing_ok=True)


def _finite(value):
    return float(value) if math.isfinite(value) else None


def _run(tool, seconds):
    status = tool.RunAndWaitWithTimeout(seconds)
    if tool.IsRunning:
        tool.Cancel()
        raise TimeoutError(f"{tool.Status}: {status}")
    if not tool.Succeeded:
        raise RuntimeError(f"{tool.Status}: {tool.ErrorMessage}")


def _settings(tool):
    names = ("SetupMode", "SetupChange", "SetupPolynomial", "SetupCache", "SetupCore", "Criterion", "CriterionComp",
             "CriterionField", "CriterionSampling", "CriterionCycle", "NumberOfRuns", "NumberToSave",
             "MonteCarloStatistic", "MaximumCriteria", "MTFFrequency", "IsForceRayAimingUsed", "IsSeperateFieldConfigurationsUsed",
             "UseDataRetention", "SaveTolDataFile")
    values = {}
    for name in names:
        value = getattr(tool, name)
        values[name] = value if isinstance(value, (float, int, bool)) else str(value)
    values["CriterionComp"] = str(tool.GetCriterionCompAt(tool.CriterionCompIndex))
    values["Criterion"] = str(tool.GetCriterionAt(tool.CriterionIndex))
    return values


def _column(metadata):
    params = []
    for i in range(metadata.NumberOfParameters):
        p = metadata.GetParameter(i)
        v = p.DoubleValue if p.IsDouble else p.IntValue if p.IsInt else str(p.StringValue)
        params.append([str(p.Name), v])
    return {"name": str(metadata.Name), "params": params}


def _sensitivity(data):
    if data is None or not data.NumberOfCriteria:
        return None
    criteria = [{"name": str(c.Name), "nominal": _finite(c.NominalValue)} for c in
                (data.GetCriterion(i) for i in range(data.NumberOfCriteria))]
    rows = []
    for i in range(data.NumberOfResultOperands):
        op = data.GetOperand(i)
        effects = [op.GetEffectOnCriterion(j) for j in range(op.NumberOfCriteria)]
        rows.append({**_column(op), "operand": str(op.OperandType), "limits": [_finite(op.Minimum), _finite(op.Maximum)],
                     "effect": [[_finite(e.EstimatedChangeMinimum), _finite(e.EstimatedChangeMaximum)] for e in effects]})
    comp = []
    for i in range(data.NumberOfCompensators):
        c = data.GetCompensator(i)
        comp.append({**_column(c), "operand": str(c.OperandType), "min": _finite(c.Minimum), "max": _finite(c.Maximum),
                     "mean": _finite(c.Mean), "sd": _finite(c.PopulationStandardDeviation)})
    return {"criteria": criteria, "rows": rows, "compensators": comp}


def _monte_carlo(data):
    if data is None or data.Values is None or not data.Values.Rows:
        return None
    matrix = data.Values
    columns = []
    for i in range(matrix.Cols):
        c = data.GetMetadata(i)
        stats = c.SummaryStatistics
        columns.append({**_column(c), "operand": str(c.GetOperandType()) if c.IsOperand else None,
                        "mean": _finite(stats.Mean), "sample_sd": _finite(stats.SampleStandardDeviation),
                        "population_sd": _finite(stats.PopulationStandardDeviation), "count": stats.SampleSize})
    values = matrix.Data
    return {"columns": columns, "samples": [[_finite(values[j, i]) for i in range(matrix.Cols)] for j in range(matrix.Rows)]}


def _analyze(zos, folder, baseline, *, mode="Sensitivity", comp="ParaxialFocus", criterion="RMSSpotRadius",
             sampling=3, runs=0, distribution="Normal", change="LinearDifference", limit=0., field="UserDefined"):
    zos.load(baseline)
    api = zos.zosapi().Tools.Tolerancing
    tool = zos.system.Tools.OpenTolerancing()
    report = folder / "result.txt"
    datafile = folder / "result.ZTD"
    report.unlink(missing_ok=True)
    datafile.unlink(missing_ok=True)
    try:
        tool.Reset()
        tool.SetupMode = getattr(api.SetupModes, mode)
        tool.SetupChange = getattr(api.SetupChanges, change)
        tool.SetupCache = api.SetupCaches.RecomputeAll
        tool.SetupCore = 1
        tool.Criterion = getattr(api.Criterions, criterion)
        tool.CriterionComp = getattr(api.CriterionComps, comp)
        tool.CriterionField = getattr(api.CriterionFields, field)
        tool.CriterionSampling = sampling
        tool.NumberOfRuns = runs
        tool.NumberToSave = 0
        tool.IsShowCompensatorsUsed = True
        tool.IsForceRayAimingUsed = False
        tool.IsOverlayGraphicsUsed = False
        tool.MonteCarloStatistic = getattr(api.MonteCarloStatistics, distribution)
        if limit:
            tool.MaximumCriteria = limit
        tool.OutputFile = report.name
        tool.UseDataRetention = True
        tool.SaveTolDataFile = True
        tool.TolDataFile = datafile.stem
        tool.OpenDataViewer = False
        settings = _settings(tool)
        _run(tool, 240)
        if not report.exists():
            result_path = Path(str(tool.ResultFilename))
            if not result_path.is_file():
                raise FileNotFoundError(f"no tolerance report: {result_path}; directory: {list(folder.iterdir())}")
            report = result_path
        report_text = _read_text_export(report)
    finally:
        tool.Close()
    viewer = zos.system.Tools.OpenToleranceDataViewer()
    try:
        viewer.UseSystemTolerances()
        _run(viewer, 45)
        sensitivity = _sensitivity(viewer.SensitivityData)
        mc = _monte_carlo(viewer.MonteCarloData) if runs else None
    finally:
        viewer.Close()
    lines = [line for line in report_text.splitlines() if not line.startswith(("File :", "Date :", "File:", "Date:"))]
    return {"settings": settings, "report": "\n".join(lines), "sensitivity": sensitivity, "monte_carlo": mc}


def record(zos, name, directory, *, groups=("sensitivity", "inverse", "monte_carlo")):
    if name not in NAMES:
        raise ValueError(f"unknown sequential tolerance case {name}")
    folder = Path(directory).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    zos.load(CASES / f"{name}.zmx")
    wizard = zos.system.TDE.SEQToleranceWizard.ToleranceSettings
    wizard.CommonSettings.Apply()
    baseline = folder / f"{name}.zmx"
    zos.export_native(baseline)
    rows = [line.strip() for line in decode_zmx_bytes(baseline.read_bytes()).splitlines() if line.startswith("TOL ")]
    plans = []
    if "sensitivity" in groups:
        plans += [(f"sensitivity_{label}", {"comp": comp}) for label, comp in
                  (("paraxial", "ParaxialFocus"), ("none", "None"), ("dls", "OptimizeAll_DLS"))]
        if name == "sequential":
            plans.append(("sensitivity_rss", {"change": "RSSDifference"}))
    if "inverse" in groups:
        plans += [("inverse_increment", {"mode": "InverseIncrement", "limit": .0002})]
    if "monte_carlo" in groups:
        n = 512 if name == "sequential" else 128
        for dist in (("Normal", "Uniform", "Parabolic") if name == "sequential" else ("Normal",)):
            plans.append(("monte_carlo_" + dist.lower(), {"mode": "SkipSensitivity", "runs": n, "distribution": dist}))
    for key, options in plans:
        print(f"[toler/reports/{name}/{key}]", flush=True)
        result = _analyze(zos, folder, baseline, **options)
        _write(DEST / f"{name}_{key}.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name, "tolerances": rows, **result})
        if key == "inverse_increment":
            ref_path = DEST / f"{name}_sensitivity_paraxial.json"
            if ref_path.is_file():
                ref = json.loads(ref_path.read_text(encoding="utf-8"))
                nominal = ref["sensitivity"]["criteria"][0]["nominal"]
                inverse = _analyze(zos, folder, baseline, mode="InverseLimit", limit=nominal + .0002)
                _write(DEST / f"{name}_inverse_limit.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name, "tolerances": rows, **inverse})


def record_criteria(zos, name, directory):
    """单半径公差使不同准则、对称场及抽样数可单独重放。"""
    from toler_truth import _add

    folder = Path(directory).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    zos.load(CASES / f"{name}.zmx")
    ed = zos.system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    surf = 5 if name == "folded" else 1
    _add(zos, 1, "SEED", (71, 0, 0))
    _add(zos, 2, "TRAD", (surf, 0, 0), -.2, .3)
    zos.merit_clear()
    waves = zos.system.SystemData.Wavelengths
    primary = next(i for i in range(1, waves.NumberOfWavelengths + 1) if waves.GetWavelength(i).IsPrimary)
    zos.merit_add([{"type": "EFFL", "params": [0, primary], "target": 75., "weight": 1}])
    path = folder / "criterion_probe.zmx"
    zos.export_native(path)
    records = {}
    kinds = ("RMSSpotRadius", "RMSSpotX", "RMSSpotY", "RMSWavefront", "MeritFunction", "BoresightError",
             "GeometricMTFAverage", "GeometricMTFTan", "GeometricMTFSag", "DiffMTFAverage", "DiffMTFTan", "DiffMTFSag")
    for kind in kinds:
        print(f"[toler/criterion/{name}/{kind}]", flush=True)
        records[kind] = _analyze(zos, folder, path, comp="None", criterion=kind)
    if name == "sequential":
        for sampling in (1, 2, 4):
            records[f"spot_sampling_{sampling}"] = _analyze(zos, folder, path, comp="None", sampling=sampling)
        for field in ("Y_Symmetric", "XY_Symmetric"):
            records[field] = _analyze(zos, folder, path, comp="None", field=field)
        for n in (4, 8, 10, 20, 32, 50, 100, 200, 250):
            r = _analyze(zos, folder, path, comp="None", mode="SkipSensitivity", runs=n, criterion="MeritFunction")
            records[f"yield_{n}"] = {"samples": [v[0] for v in r["monte_carlo"]["samples"]],
                                     "levels": [line for line in r["report"].splitlines() if "%" in line]}
        rows = {}
        for dist in ("Normal", "Uniform", "Parabolic"):
            r = _analyze(zos, folder, path, comp="None", mode="SkipSensitivity", runs=512, sampling=1, distribution=dist)
            rows[dist] = r
        _write(DEST / "single_operand_mc.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name,
               "zmx": decode_zmx_bytes(path.read_bytes()), "runs": rows})
        boundaries = {}
        for n in (251, 499, 500, 501):
            r = _analyze(zos, folder, path, comp="None", mode="SkipSensitivity", runs=n, criterion="MeritFunction")
            boundaries[n] = [int(line.split("%")[0]) for line in r["report"].splitlines() if "%" in line]
        mtf = _analyze(zos, folder, path, comp="None", mode="SkipSensitivity", runs=32, criterion="GeometricMTFAverage")
        _write(DEST / "yield_boundaries.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name, "levels": boundaries,
               "mtf_samples": [row[0] for row in mtf["monte_carlo"]["samples"]],
               "mtf_levels": [line.strip() for line in mtf["report"].splitlines() if "%" in line]})
        record_zernike_draws(zos, folder / "zernike")
    _write(DEST / f"{name}_criteria.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name,
           "zmx": decode_zmx_bytes(path.read_bytes()), "runs": records})


def record_zernike_draws(zos, directory):
    """在同一片的两个面上抽取 Fringe 和 Standard 系数，用实际 MC 镜头核对幅度与归一化。"""
    from toler_truth import _add

    folder = Path(directory).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    zos.load(CASES / "sequential.zmx")
    ed = zos.system.TDE
    ed.RemoveOperandsAt(1, ed.NumberOfOperands)
    wizard = ed.SEQToleranceWizard.ToleranceSettings
    wizard.CommonSettings.ResetSettings()
    wizard.TestWavelength = .6328
    wizard.CommonSettings.Apply()
    for i in range(ed.NumberOfOperands, 0, -1):
        if str(ed.GetOperandAt(i).Type) != "TWAV":
            ed.RemoveOperandAt(i)
    _add(zos, 2, "SEED", (461, 0, 0))
    _add(zos, 3, "STAT", (1, 0, 0))
    _add(zos, 4, "TEXI", (1, 7, 4), -.3, .3)
    _add(zos, 5, "TEZI", (2, 7, 4), -.0003, .0003)
    baseline = folder / "zernike.zmx"
    zos.save_as(baseline)
    raw = decode_zmx_bytes(baseline.read_bytes())
    wave = next(line.split()[4] for line in raw.splitlines() if line.startswith("TOL TWAV"))
    if float(wave) != .6328:
        raise RuntimeError("unexpected Zernike test wavelength")
    tool = zos.system.Tools.OpenTolerancing()
    try:
        api = zos.zosapi().Tools.Tolerancing
        tool.SetupMode = api.SetupModes.SkipSensitivity
        tool.CriterionComp = getattr(api.CriterionComps, "None")
        tool.Criterion = api.Criterions.RMSSpotRadius
        tool.CriterionField = api.CriterionFields.UserDefined
        tool.CriterionSampling = 1
        tool.SetupCore = 1
        tool.NumberOfRuns = 512
        tool.NumberToSave = 3
        tool.UseDataRetention = True
        tool.OpenDataViewer = False
        _run(tool, 150)
    finally:
        tool.Close()
    viewer = zos.system.Tools.OpenToleranceDataViewer()
    try:
        viewer.UseSystemTolerances()
        _run(viewer, 30)
        m = viewer.MonteCarloData
        result = _monte_carlo(m)
        coeffs = {}
        for i in range(m.Values.Cols):
            c = m.GetMetadata(i)
            if str(c.GetOperandType()) in ("TEXI", "TEZI"):
                t = c.AsTeziData()
                if t is not None and t.Coefficients is not None:
                    a = t.Coefficients
                    net = a.Data
                    coeffs[str(c.GetOperandType())] = [[_finite(net[j,k]) for k in range(a.Cols)] for j in range(a.Rows)]
    finally:
        viewer.Close()
    lenses = [decode_zmx_bytes((folder/f"MC_T{i:04d}.zmx").read_bytes()) for i in (1, 2, 3)]
    _write(DEST/"zernike_draws.json", {"source": "OpticStudio 24.1 ZOS-API", "zmx": raw,
                                      "mc": result, "coefficients": coeffs, "sample_lenses": lenses})
