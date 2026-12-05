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
NAMES = ("sequential", "iris", "reflective", "iris_no_apertures", "iris_vignetting", "reflective_no_obscuration",
         "mixed", "non_sequential", "sequential_weights")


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
    if set(names) - set(NAMES):
        raise ValueError(f"unknown rays cases: {set(names) - set(NAMES)}")
    DEST.mkdir(parents=True, exist_ok=True)
    _save(DEST / "analysis_types.json", zos.analysis_types())
    for name in names or NAMES:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            native = CASES / f"{name}.zmx"
            if native.exists():
                zos.load(native)
            else:
                if name == "sequential_weights":
                    raw = case_variants.base("sequential")
                    raw["wavelengths"]["weights"] = [1., .5, .25]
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
            print(f"{name}: {len(data['analyses'])} analyses, {len(data['operands'])} operands", flush=True)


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
        for lo, hi in ((1, len(waves)), (len(waves), 1)):
            op("LACL", lo, hi)
            for z in (0., .4, 1.):
                op("AXCL", lo, hi, [z])
                op("SPCH", lo, hi, [z])
        for name in ("ISNA", "OBSN"):
            op(name, 0, 0)
        for name in ("EFLX", "EFLY"):
            op(name, 1, image - 1)
    return {"case": case, "analyses": analyses, "operands": operands}
