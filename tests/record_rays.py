"""几何分析的真机录入；由 record_truth.py rays 调用。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import case_variants
from saos import fast, prescription
from saos.backend.zos import _read_text_export

from rtc import zmx

CASES = case_variants.CASES
DEST = CASES.parent / "rtc" / "rays"
FANS = ("RayFan", "OpticalPathFan", "PupilAberrationFan")
POSED = ("folded", "sequential_explicit")
NAMES = ("sequential", "iris", "reflective", "iris_no_apertures", "iris_vignetting", "reflective_no_obscuration",
         "mixed", "non_sequential", "sequential_weights", "sequential_x", *POSED)


def _save(file, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=file.parent, delete=False) as out:
        path = Path(out.name)
        try:
            json.dump(data, out, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
            out.write("\n")
        except BaseException:
            out.close()
            path.unlink()
            raise
    try:
        os.replace(path, file)
    finally:
        path.unlink(missing_ok=True)


def _analysis(zos, name, options, text_path):
    text_path.unlink(missing_ok=True)
    result = zos.analysis(name, options, text_path)
    return {"analysis": name, "options": options, "series": result["series"], "grids": result["grids"],
            "spot": result.get("spot"), "status": result["status"], "messages": result["messages"],
            "problems": result["problems"], "text": _read_text_export(text_path)}


def _groups(zos, field, primary):
    result = []
    for ops in [("TRAE", "TRAD", "TRAE", "TRAE"), ("TRAD", "TRAE", "TRAD", "TRAE"),
                *(tuple([op] * 4) for op in ("ANAC", "ANCX", "ANCY"))]:
        rows = [{"type": op, "params": [0, w, *field, px, py], "target": 0., "weight": weight}
                for op, (w, px, py, weight) in zip(ops, [(1, .2, -.4, 1), (1, -.55, .65, 2),
                                                        (primary, .3, .2, 1), (primary, -.7, .4, 3)])]
        zos.merit_clear()
        zos.merit_add(rows)
        result.append({"rows": rows, "values": [r["value"] for r in zos.merit_rows()]})
    return result


def record(zos, names):
    from record_ray_energy import record_energy
    from record_ray_power import record_power_maps

    if set(names) - set(NAMES):
        raise ValueError(f"unknown rays cases: {set(names) - set(NAMES)}")
    DEST.mkdir(parents=True, exist_ok=True)
    _save(DEST / "analysis_types.json", zos.analysis_types())
    for name in names or NAMES:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            if name in POSED:
                _record_posed(zos, name, folder)
                continue
            native = CASES / f"{name}.zmx"
            if native.exists():
                zos.load(native)
            else:
                if name in ("sequential_weights", "sequential_x"):
                    raw = case_variants.base("sequential")
                    if name == "sequential_weights":
                        raw["wavelengths"]["weights"] = [1., .5, .25]
                    else:
                        raw["fields"]["x"] = [0., 1., 2.]
                else:
                    raw = case_variants.BY_NAME[name].prescription()
                zos.build(prescription.normalize(raw))
                native = folder / f"{name}.zmx"
                zos.export_native(native)
            lens = zmx.parse(native)
            fields = fast.field_points(lens)
            data = {"case": name, "fields": fields, "analyses": [], "operands": []}
            if native.parent == folder:
                data["zmx"] = zmx.decode_zmx_bytes(native.read_bytes())
            text_path = folder / "analysis.txt"
            for analysis in (*FANS, "StandardSpot", "ThroughFocusSpot", "FullFieldSpot"):
                settings = [{}]
                if name not in ("non_sequential", "mixed"):
                    settings.extend({"Wavelength": w} for w in range(1, len(lens.active_wavelengths) + 1))
                    if analysis == "StandardSpot":
                        settings.extend([{"Pattern": "Square", "RayDensity": 9}, {"Pattern": "Dithered", "RayDensity": 5},
                                         {"ReferTo": "Centroid"}, {"ReferTo": "Middle"}, {"ReferTo": "Vertex"},
                                         {"ShowAiryDisk": True, "RayDensity": 3}])
                    if analysis in FANS:
                        settings.append({"NumberOfRays": 7, "CheckApertures": False})
                    if analysis == "RayFan":
                        settings.append({"NumberOfRays": 8, "Tangential": "Aberration_X", "Sagittal": "Aberration_Y"})
                    if name in ("iris", "sequential") and analysis in ("RayFan", "OpticalPathFan"):
                        settings.extend({"NumberOfRays": 7, "Field": 3, "Surface": k}
                                        for k in ((1, 6, 8) if name == "iris" else (1, 2, 3)))
                    if name == "iris_vignetting" and analysis in FANS:
                        settings.append({"VignettedPupil": False})
                for options in settings:
                    if name == "non_sequential":
                        run = zos.system.Analyses.New_Analysis(getattr(zos.zosapi().Analysis.AnalysisIDM, analysis))
                        if run is None:
                            data["analyses"].append({"analysis": analysis, "options": options, "available": False})
                            continue
                        run.Close()
                    result = _analysis(zos, analysis, options, text_path)
                    data["analyses"].append(result)
            if name not in ("non_sequential", "mixed"):
                data["groups"] = _groups(zos, fields[-1], lens.primary_wave)
                image = max(s.index for s in lens.surfaces)
                for w in range(len(lens.active_wavelengths) + 1):
                    for h in fields:
                        for px, py in [(0.2, -0.4), (-0.55, 0.65), (0., 0.)]:
                            coords = [*h, px, py]
                            if w == 0:
                                continue
                            for op in ("TRAD", "TRAE", "TRAI", "ANAR", "ANAX", "ANAY", "ANAC", "ANCX", "ANCY"):
                                surfaces = (0, 1, image - 1, image) if op == "TRAI" else (0,)
                                for surf in surfaces:
                                    data["operands"].append([op, surf, w, coords, zos.operand(op, surf, w, coords)])
                        for sample in (1, 2, 3, 4, 6):
                            for op in ("RSCE", "RSCH", "RSRE", "RSRH"):
                                data["operands"].append([op, sample, w, h, zos.operand(op, sample, w, h)])
            _save(DEST / f"{name}.json", data)
            _save(DEST / f"{name}_geometry.json", _geometry(zos, lens, fields, name, text_path))
            record_energy(zos, lens, name, text_path)
            if name not in ("mixed", "non_sequential"):
                _save(DEST / f"{name}_focus.json", _focus_series(zos, lens, text_path))
                _save(DEST / f"{name}_footprints.json", _footprint_samples(zos, lens, folder))
            if name in ("sequential", "iris", "reflective"):
                _save(DEST / f"{name}_auxiliary.json", _auxiliary(zos, lens))
                _save(DEST / f"{name}_scans.json", _scan_options(zos, text_path))
                record_power_maps(zos, lens, name, text_path)
                _save(DEST / f"{name}_cardinal.json", _cardinal(zos, lens, name, folder))
                if name == "sequential":
                    raw = case_variants.base(name)
                    raw["object"]["thickness"] = 250.
                    label = "sequential_finite"
                else:
                    label = "iris_stop_front" if name == "iris" else "reflective_stop_on_secondary"
                    raw = case_variants.BY_NAME[label].prescription()
                zos.build(prescription.normalize(raw))
                saved = folder / "variant.zmx"
                zos.export_native(saved)
                _save(DEST / f"{label}_cardinal.json", _cardinal(zos, zmx.parse(saved), label, folder))
            if name == "sequential":
                _save(DEST / "illumination_slits.json", _illumination_slits(zos, folder))
                _save(DEST / "sequential_biocular.json", _biocular(zos, folder))
            print(f"{name}: {len(data['analyses'])} analyses, {len(data['operands'])} operands", flush=True)


def _record_posed(zos, case, folder):
    if case == "folded":
        source = native = CASES / "folded.zmx"
    else:
        source = DEST.parent / "geometry" / f"{case}.json"
        native = folder / f"{case}.zmx"
        native.write_text(json.loads(source.read_text(encoding="utf-8"))["zmx"], encoding="utf-16", newline="")
    zos.load(native)
    lens = zmx.parse(native)
    waves = range(1, len(lens.active_wavelengths) + 1)
    field = len(lens.fields)
    image = len(lens.surfaces) - 1
    primary = lens.primary_wave
    analyses = []
    for name in (*FANS, "StandardSpot", "FieldCurvatureAndDistortion", "GridDistortion",
                 "FootprintSettings", "RelativeIllumination"):
        options = [{}]
        if name != "FootprintSettings":
            options.extend({"Wavelength": w} for w in waves)
        if name in FANS:
            options.append({"NumberOfRays": 7, "CheckApertures": False})
        if name in ("RayFan", "OpticalPathFan"):
            options.extend({"NumberOfRays": 7, "Field": field, "Surface": s} for s in (1, image // 2))
        if name == "RayFan":
            options.append({"NumberOfRays": 8, "Tangential": "Aberration_X", "Sagittal": "Aberration_Y"})
        if name == "StandardSpot":
            options.extend([{"Pattern": "Square", "RayDensity": 9}, {"ReferTo": "Centroid"},
                            {"ReferTo": "Middle"}, {"ReferTo": "Vertex"}, {"ShowAiryDisk": True}])
        if name == "FieldCurvatureAndDistortion":
            options.extend([{"Distortion": "F_Theta"}, {"Distortion": "Cal_F_TanTheta"}, {"ScanType": "Plus_X"},
                            {"Distortion": "SMIA_TV", "FieldAspectRatio": .6}])
        if name == "GridDistortion":
            options.append({"Field": 2, "GridNumber": 2, "FieldWidth": 2., "Aspect": 1.5})
        if name == "RelativeIllumination":
            options.append({"Wavelength": primary, "RayDensity": 32})
        analyses.extend(_analysis(zos, name, o, folder / "analysis.txt") for o in options)

    operands = []

    def op(name, i, w, data):
        operands.append([name, i, w, data, zos.operand(name, i, w, data)])

    for w in waves:
        for f in range(1, field + 1):
            for name in ("SFNO", "TFNO"):
                op(name, f, w, [])
    for h in ([0., 0.], [.2, .7]):
        for name in ("FCGS", "FCGT"):
            op(name, 0, primary, h)
    for ref in (0, 2):
        for component in range(4):
            op("ABCD", ref, primary, [component])
        op("DISG", ref, primary, [.2, .7])
        op("DIMX", ref, primary, [])
        op("DISA", ref, primary, [0, 2, 30., .1, -.2, 32.])
        op("SMIA", ref, primary, [2., 3.])
    op("DISC", 0, primary, [])
    for f in (1, 2):
        for name in ("RELI", "EFNO"):
            op(name, 10, primary, [f, 0])
    result = {"case": case, "source": source.relative_to(CASES.parent).as_posix(), "analyses": analyses,
              "operands": operands, "footprints": _footprint_samples(zos, lens, folder)}
    _save(DEST / f"{case}_posed.json", result)
    print(f"{case}: {len(analyses)} analyses, {len(operands)} operands, {len(result['footprints'])} footprints", flush=True)


def _footprint_samples(zos, lens, folder):
    analysis = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.FootprintSettings)
    rows = []
    image = len(lens.surfaces)-1
    options = [(surface, len(lens.fields), lens.primary_wave, density, delete)
               for surface in sorted({1, image//2, image}) for density in (0, 1, 2) for delete in (0, 1)]
    options.extend((image, field, wave, 0, 1) for field in range(1, len(lens.fields)+1)
                   for wave in range(len(lens.active_wavelengths)+1))
    try:
        settings = analysis.GetSettings()
        cfg = str(folder / "footprint.CFG")
        settings.SaveTo(cfg)
        for values in options:
            for key, value in zip(("SURFACE", "FIELD", "WAVELENGTH", "RAYDENSITY", "DELETEVIGNETTED"), values):
                settings.ModifySettings(cfg, "FOO_"+key, str(value))
            settings.LoadFrom(cfg)
            analysis.ApplyAndWaitForCompletion()
            result = analysis.GetResults()
            text_path = folder / "footprint.txt"
            text_path.unlink(missing_ok=True)
            result.GetTextFile(str(text_path))
            rows.append({"settings": values, "text": _read_text_export(text_path)})
    finally:
        analysis.Close()
    return rows


def _scan_options(zos, text_path):
    scans = [_analysis(zos, "FieldCurvatureAndDistortion", {"Distortion": "SMIA_TV", "FieldAspectRatio": aspect}, text_path)
             for aspect in (1., .6)]
    for field, number, width, aspect in ((2, 2, 2., 1.5), (1, 3, 6., .7)):
        scans.append(_analysis(zos, "GridDistortion", {"Field": field, "GridNumber": number,
                                                       "FieldWidth": width, "Aspect": aspect}, text_path))
    for direction in ("Plus_X", "Minus_X", "Minus_Y"):
        scans.append(_analysis(zos, "FieldCurvatureAndDistortion", {"Distortion": "SMIA_TV", "FieldAspectRatio": .6,
                                                                     "ScanType": direction}, text_path))
    return scans


def _auxiliary(zos, lens):
    rows = []
    for w in range(1, len(lens.active_wavelengths) + 1):
        for surface in range(1, len(lens.surfaces)):
            rows.append(["YNIP", surface, w, [], zos.operand("YNIP", surface, w, [])])
        for ref in (0, 2):
            for xy in ([2., 3.], [6., 4.], [0., 0.]):
                rows.append(["SMIA", ref, w, xy, zos.operand("SMIA", ref, w, xy)])
    return {"operands": rows}


def _biocular(zos, folder):
    raw = case_variants.base("sequential")
    raw["configurations"] = [{"operand": "THIC", "params": [2], "values": [3., 5.]}]
    zos.build(prescription.normalize(raw))
    destination = folder / "biocular.zmx"
    zos.export_native(destination)
    rows = []
    for w in (1, 2, 3):
        for left, right in ((1, 2), (2, 1)):
            for direction, xy in ((0, [0., 0.]), (0, [1., 2.]), (0, [-2., 1.]), (1, [.04, .02])):
                for name in ("BIOC", "BIOD"):
                    args = [w, direction, *xy]
                    rows.append([name, left, right, args, zos.operand(name, left, right, args)])
    return {"zmx": zmx.decode_zmx_bytes(destination.read_bytes()), "operands": rows}


def _focus_series(zos, lens, text_path):
    last = len(lens.surfaces) - 1
    rows = []
    for w in range(1, len(lens.active_wavelengths) + 1):
        rows.append(["BSER", 0, w, [], zos.operand("BSER", 0, w, [])])
    for name in ("EFLX", "EFLY"):
        for first, end in ((1, last), (1, 2), (2, last - 1)):
            rows.append([name, first, end, [], zos.operand(name, first, end, [])])
    surface = zos.system.LDE.GetSurfaceAt(last - 1)
    original = surface.Thickness
    original_solve = surface.ThicknessCell.GetSolveData()
    samples = []
    try:
        surface.ThicknessCell.MakeSolveFixed()
        for offset in (-.1, -.05, 0., .05, .1):
            surface.Thickness = original + offset
            result = _analysis(zos, "StandardSpot", {}, text_path)
            samples.append({"offset": offset, "spot": result["spot"], "text": result["text"]})
    finally:
        surface.Thickness = original
        surface.ThicknessCell.SetSolveData(original_solve)
    return {"operands": rows, "samples": samples}


def _geometry(zos, lens, fields, case, text_path):
    analyses, operands = [], []
    waves = range(1, len(lens.active_wavelengths) + 1)
    for name in ("FieldCurvatureAndDistortion", "GridDistortion", "LateralColor", "LongitudinalAberration",
                 "FocalShiftDiagram", "RelativeIllumination", "FootprintSettings", "VignettingDiagramSettings",
                 "CardinalPoints", "SystemData"):
        run = zos.system.Analyses.New_Analysis(getattr(zos.zosapi().Analysis.AnalysisIDM, name))
        if run is None:
            analyses.append({"analysis": name, "available": False})
            continue
        if case == "non_sequential":
            try:
                text_path.unlink(missing_ok=True)
                run.ApplyAndWaitForCompletion()
                result = run.GetResults()
                if result:
                    result.GetTextFile(str(text_path))
                analyses.append({"analysis": name, "text": _read_text_export(text_path)})
            finally:
                run.Close()
            continue
        run.Close()
        settings = [{}]
        if name in ("FieldCurvatureAndDistortion", "GridDistortion", "RelativeIllumination"):
            settings.extend({"Wavelength": w} for w in waves)
        if name == "FieldCurvatureAndDistortion":
            settings.append({"ScanType": "Plus_X"})
            settings.extend({"Distortion": method} for method in ("F_Theta", "Cal_F_Theta", "Cal_F_TanTheta"))
        if name == "RelativeIllumination" and case in ("sequential", "iris"):
            settings.extend({"Wavelength": lens.primary_wave, "RayDensity": n} for n in (32, 64, 128))
        if name == "LateralColor":
            settings.extend([{"AllWavelengths": True}, {"UseRealRays": False}])
        for options in settings:
            analyses.append(_analysis(zos, name, options, text_path))

    def op(name, int1, int2, coords=()):
        operands.append([name, int1, int2, coords, zos.operand(name, int1, int2, list(coords))])

    if case not in ("mixed", "non_sequential"):
        image = max(s.index for s in lens.surfaces)
        for w in waves:
            for n, h in enumerate(fields, 1):
                for name in ("FCGS", "FCGT"):
                    op(name, 0, w, h)
                op("DISG", 1, w, [*h, 0., 0.])
                for coord in (0, 1, 2, 3):
                    op("ABCD", n, w, [coord])
                op("DISG", n, w, [.31, .48, .21, -.34])
                op("DISG", n, -w, [.31, .48, .21, -.34])
                for mode in (0, 1, 2):
                    op("DISA", 1, w, [mode, n, 30., .1, -.2, 32.])
                for mode in (0, 1):
                    op("DIMX", n, w, [mode])
                for name in ("SFNO", "TFNO"):
                    op(name, n, w)
                for samp in (4, 10):
                    op("RELI", samp, w, [n, 0])
                for name in ("CENX", "CENY"):
                    for surface in (1, image):
                        op(name, surface, w, [n, 0, 5])
                for name in ("PARX", "PARZ", "PARR", "PARA", "PARB", "PARC", "PANA", "PANB", "PANC", "PATX"):
                    for surface in (1, image - 1, image):
                        op(name, surface, w, [*h, .2, -.4])
            for z in (0., .4, 1.):
                op("LONA", w, 0, [z])
                op("OSCD", 0, w, [z])
            for name in ("PMAG", "AMAG", "LINV", "PIMH"):
                op(name, 0, w)
            for which in (0, 1):
                op("DISC", 0, w, [which])
            for surface in range(1, image):
                op("POWR", surface, w)
        if case in ("sequential", "iris", "iris_no_apertures"):
            for samp in (*range(5, 21), 32, 49, 50, 51, 64):
                op("EFNO", samp, lens.primary_wave, [1, 0])
        for lo, hi in ((1, len(waves)), (len(waves), 1)):
            op("LACL", lo, hi)
            for z in (0., .4, 1.):
                op("AXCL", lo, hi, [z])
                op("SPCH", lo, hi, [z])
        for w in (0, lens.primary_wave):
            for opname in ("RSCE", "RSCH"):
                op(opname, 1, w, [0., .6])
            for opname in ("CENX", "CENY", "CNAX", "CNAY", "CNPX", "CNPY"):
                for surface in (0, 1):
                    for samp in (5, 10):
                        op(opname, surface, w, [len(fields), 0, samp] if opname.startswith("CE") else [*fields[-1], 0, samp])
        for name in ("ISNA", "OBSN"):
            op(name, 0, 0)
        for name in ("EFLX", "EFLY"):
            op(name, 1, image - 1)
    return {"case": case, "analyses": analyses, "operands": operands}


def _cardinal(zos, lens, case, folder):
    image = max(s.index for s in lens.surfaces)
    rows = []
    for w in range(1, len(lens.active_wavelengths) + 1):
        if case in ("sequential", "iris", "reflective"):
            for surface in range(1, image):
                rows.append(["EFLA", surface, w, [], zos.operand("EFLA", surface, w, [])])
        for start, end in ((1, image), (1, 2), (2, image - 1)):
            for direction in (0, 1):
                for item in range(12):
                    args = [w, direction, item]
                    rows.append(["CARD", start, end, args, zos.operand("CARD", start, end, args)])
        for name in ("PMAG", "AMAG", "LINV", "PIMH"):
            rows.append([name, 0, w, [], zos.operand(name, 0, w, [])])
    for name in ("OBSN", "ISNA"):
        rows.append([name, 0, 0, [], zos.operand(name, 0, 0, [])])
    path = folder / f"{case}.zmx"
    zos.export_native(path)
    return {"case": case, "zmx": zmx.decode_zmx_bytes(path.read_bytes()), "operands": rows}


def _illumination_slits(zos, folder):
    rows = []
    for step in range(1, 21):
        raw = case_variants.base("sequential")
        width = 5*step/20
        raw["surfaces"][0]["aperture"] = {"type": "rectangular", "x_half": width, "y_half": 5.}
        zos.build(prescription.normalize(raw))
        native = folder / "slit.zmx"
        zos.export_native(native)
        rows.append({"x_half": width, "zmx": zmx.decode_zmx_bytes(native.read_bytes()),
                     "efno": zos.operand("EFNO", 10, 2, [1., 0.])})
    return rows
