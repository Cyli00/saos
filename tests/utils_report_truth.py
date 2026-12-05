"""录制公开 ZOS-API 的处方、系统摘要与一维、二维通用图文本。"""

import json
import math
import os
import tempfile
from pathlib import Path

from saos.backend.zos import _read_text_export


CASES = Path(__file__).parent / "fixtures" / "cases"
DEST = CASES.parent / "rtc" / "utils"
NAMES = ("sequential", "iris", "reflective", "folded", "mixed", "non_sequential")


def _analysis(zos, root, name, options):
    api = zos.zosapi().Analysis
    run = zos.system.Analyses.New_Analysis(getattr(api.AnalysisIDM, name))
    if run is None:
        return None
    try:
        if options:
            settings = run.GetSettings()
            cfg = str(root / f"{name}.CFG")
            settings.SaveTo(cfg)
            for key, value in options.items():
                settings.ModifySettings(cfg, key, str(value))
            settings.LoadFrom(cfg)
        run.ApplyAndWaitForCompletion()
        path = root / f"{name}.txt"
        path.unlink(missing_ok=True)
        if not run.GetResults().GetTextFile(str(path)):
            raise ValueError(f"{name} could not export its result")
        text = _read_text_export(path).replace("\r", "").partition("FILES USED:")[0]
        return "\n".join(line for line in text.splitlines()
                         if not line.startswith(("Date :", "File :")))
    finally:
        run.Close()


def _save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump(data, out, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
            out.write("\n")
        except BaseException:
            out.close()
            tmp.unlink()
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _surface_references(zos):
    image = int(zos.system.LDE.NumberOfSurfaces) - 1
    waves = zos.system.SystemData.Wavelengths
    wave = next(i for i in range(1, int(waves.NumberOfWavelengths) + 1) if waves.GetWavelength(i).IsPrimary)
    rows = []
    for surface in range(1, image + 1):
        rotation, vertex = zos.global_matrix(surface)
        query = [("PARY", surface, wave, [0, 0, 0, 1]), ("PATY", surface, wave, [0, 0, 0, 1]),
                 ("PARY", surface, wave, [0, 1, 0, 0]), ("PATY", surface, wave, [0, 1, 0, 0])]
        if surface < image:
            query += [("ETVA", surface, axis, []) for axis in (0, 1)]
            query += [(key, surface, surface, []) for key in ("VOLU", "TMAS")]
            query.append(("EFLA", surface, wave, []))
        values = []
        for op, first, second, data in query:
            value = zos.operand(op, first, second, data)
            values.append([op, first, second, data, value if math.isfinite(value) else None])
        rows.append({"surface": surface, "rotation": rotation.tolist(), "vertex": vertex.tolist(), "operands": values})
    return rows


def record(zos, directory, name):
    """每个案例都从原生输入开始，使用当前会话录制报告和通用图。"""
    if name not in NAMES:
        raise ValueError(f"unknown report fixture {name}")
    directory = Path(directory)
    zos.load(CASES / f"{name}.zmx")
    reports = {key: _analysis(zos, directory, key, {}) for key in ("SystemData", "PrescriptionDataSettings")}
    references = [] if name in ("mixed", "non_sequential") else _surface_references(zos)
    _save(DEST / "reports" / f"{name}.json",
          {"source": "OpticStudio 24.1 ZOS-API", "case": name, "reports": reports, "surfaces": references})
    if name not in ("sequential", "iris"):
        return
    scans = []
    for ndim, analysis in ((1, "UniversalPlot1D"), (2, "UniversalPlot2D")):
        prefix = f"UN{ndim}_"
        axes = [("thickness", 1, 2, 3.0, 5.0, 5)]
        if ndim == 2:
            axes.append(("radius", 1, 0, 35.0, 65.0, 4))
        options = {prefix + "OPERAND": "STHI", prefix + "PAR1": 1, prefix + "PAR2": 0, prefix + "PAR3": 1,
                   prefix + "PAR4": 0, prefix + "PAR5": 1}
        for i, (_, surface, parameter, start, stop, count) in enumerate(axes):
            suffix = "XY"[i] if ndim == 2 else ""
            for key, val in zip(("CATEGORY", "SURFACE", "PARAMETER", "STARTVAL", "STOPVAL", "STEPS"),
                                (0, surface, parameter, start, stop, count), strict=True):
                options[prefix + key + suffix] = val
        scans.append({"analysis": analysis, "axes": axes, "operand": ["STHI", 1, 0, [1, 0, 1]],
                      "settings": options, "text": _analysis(zos, directory, analysis, options)})
    _save(DEST / "scans" / f"{name}.json", {"source": "OpticStudio 24.1 ZOS-API", "case": name, "scans": scans})
    if name == "iris":
        record_volume_apertures(zos, directory)
    if name == "sequential":
        record_scan_variables(zos, directory)
        record_report_operands(zos, directory)


def record_scan_variables(zos, directory):
    """以 sequential 的两个结构和固定评价函数录入系统/MCE/Merit 扫描。"""
    from rtc.zmx import decode_zmx_bytes, parse
    from saos import prescription

    directory = Path(directory)
    p = json.loads((CASES / "sequential.json").read_text(encoding="utf-8"))
    p["configurations"] = [{"operand": "THIC", "params": [1], "values": [4.0, 4.8]}]
    zos.build(prescription.normalize(p))
    zos.merit_clear()
    zos.merit_append([{"type": "STHI", "params": [1, 0, 1., 0., 1.], "target": 3.2, "weight": 1}])
    src = directory / "scan_config.zmx"
    zos.export_native(src)
    lens = parse(src)
    nf = len(lens.fields)
    scans = []
    plans = [("field_y", 3, 1, nf + 3, 1, 5., 9., "PIMH", 0, 2, []),
             ("wavelength", 2, 1, 2*nf + 2, 1, .51, .65, "EFLA", 1, 2, []),
             ("configuration_value", 1, 2, 0, 1, 3., 5., "STHI", 1, 0, [1, 0, 1]),
             ("configuration_value", 1, 2, 0, 2, 3., 5., "STHI", 1, 0, [1, 0, 1]),
             ("thickness", 1, 0, 2, 1, 3., 5., "Merit", 0, 0, [])]
    for kind, number, category, param, surface, lo, hi, operand, i, j, data in plans:
        options = {"UN1_CATEGORY": category, "UN1_PARAMETER": param, "UN1_SURFACE": surface,
                   "UN1_STARTVAL": lo, "UN1_STOPVAL": hi, "UN1_STEPS": 5, "UN1_OPERAND": operand, "UN1_MFLINE": 0}
        options.update({f"UN1_PAR{k}": val for k, val in enumerate([i, j, *data], 1)})
        text = _analysis(zos, directory, "UniversalPlot1D", options)
        scans.append({"axis": [kind, number, surface, lo, hi, 5], "operand": [operand, i, j, data],
                      "settings": options, "text": text})
    _save(DEST / "scans" / "variables.json", {"source": "OpticStudio 24.1 ZOS-API", "case": "sequential",
                                              "zmx": decode_zmx_bytes(src.read_bytes()), "scans": scans})


def record_volume_apertures(zos, directory):
    """对 iris 末片单独改变孔径，记录体积、质量及原生 ZMX。"""
    from rtc.zmx import decode_zmx_bytes

    original = decode_zmx_bytes((CASES / "iris.zmx").read_bytes()).splitlines()
    plans = (("centered_rectangle", "SQAP 2.6 2.2 0", ""), ("decentered_rectangle", "SQAP 2.6 2.2 0", "OBDC 0.5 0"),
             ("small_rectangle", "SQAP 1 1 0", ""), ("large_rectangle", "SQAP 11 12 0", ""),
             ("centered_ellipse", "ELAP 2.6 2.2 0", ""), ("circle", "CLAP 0 2.2 0", ""), ("no_aperture", "", ""))
    rows = []
    for name, aperture, decenter in plans:
        text = "\n".join(aperture if line.lstrip().startswith("SQAP ") else
                         decenter if line.lstrip().startswith("OBDC ") else line for line in original)
        input_path = directory / "iris_volume_input.zmx"
        input_path.write_text(text + "\n", encoding="utf-16")
        zos.load(input_path)
        native = directory / "iris_volume_export.zmx"
        zos.export_native(native)
        rows.append({"name": name, "zmx": decode_zmx_bytes(native.read_bytes()),
                     "volume_cc": zos.operand("VOLU", 7, 7, []), "mass_g": zos.operand("TMAS", 7, 7, [])})
    _save(DEST / "reports" / "iris_apertures.json", {"source": "OpticStudio 24.1 ZOS-API", "experiments": rows})


def record_report_operands(zos, directory):
    """报告中的机械半口径和范围约束，及折镜前后的出瞳读数。"""
    cases = {}
    for name in NAMES:
        zos.load(CASES / f"{name}.zmx")
        image = int(zos.system.LDE.NumberOfSurfaces) - 1
        ranges = [(i, i) for i in range(image + 1)] + [(1, max(image - 1, 1)), (0, image)]
        queries = [("OMSD", i, 0, 0.) for i in range(image + 1)]
        queries += [(op, i, j, target) for op in ("OMMI", "OMMX") for i, j in ranges for target in (0., 3.)]
        path = directory / "mechanical_dimensions.MF"
        mfe = zos.system.MFE
        mfe.SaveMeritFunction(str(path))
        header = path.read_text(encoding="utf-16").splitlines()[0]
        lines = [f"{op} {i} {j} 0 0 0 0 0 0 {target} 1 0" for op, i, j, target in queries]
        path.write_text("\n".join([header, *lines]) + "\n", encoding="utf-16")
        mfe.LoadMeritFunction(str(path))
        mfe.CalculateMeritFunction()
        mfe.SaveMeritFunction(str(path))
        lines = path.read_text(encoding="utf-16").splitlines()[1:]
        rows = []
        for query, line in zip(queries, lines, strict=True):
            if query[0] != line.split()[0]:
                raise ValueError(f"OpticStudio replaced {query[0]} in the saved merit function")
            value = float(line.split()[-1])
            rows.append([*query, value if math.isfinite(value) else None])
        pupil = {} if name == "non_sequential" else {op: zos.operand(op, 0, 0, []) for op in ("EXPD", "EXPP")}
        cases[name] = {"mechanical": rows, "pupil": pupil}
    _save(DEST / "reports" / "operands.json", {"source": "OpticStudio 24.1 ZOS-API calculated native MF", "cases": cases})
