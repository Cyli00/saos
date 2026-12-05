"""用公开 ZOS-API 记录像面波前，保留原始文本的数值行及完整的小网格。"""

from __future__ import annotations

import json
import os
import tempfile

import numpy as np
from datetime import date
from pathlib import Path

import case_variants
from rtc import zmx
from saos import prescription
from saos.backend.zos import _read_text_export

DIRECTORY = Path(__file__).parent / "fixtures" / "rtc" / "wave"
BASES = ("sequential", "iris", "reflective", "mixed", "non_sequential")
ZERNIKE = ("ZernikeFringeCoefficients", "ZernikeStandardCoefficients", "ZernikeAnnularCoefficients")


POSED = ("folded", "sequential_reverse")


def variants():
    return [case_variants.Variant(name, name, "波前") for name in BASES] + [
        v for v in case_variants.ALL if v.name not in BASES and v.name != "sequential_opd"] + [v for v in case_variants.GEOMETRY if v.name in POSED]


def _numbers(text):
    start = text.find("Peak to Valley")
    if start < 0:
        return "\n".join(line.strip() for line in text.splitlines() if line.strip() and not line.startswith(("File", "Date")))
    return "\n".join(line.split("\t:")[0].strip() for line in text[start:].splitlines() if line.strip())


def record_opdx(zos, folder):
    groups = []
    for pattern in ("wizard", "grid"):
        zos.merit_clear()
        if pattern == "wizard":
            zos.merit_wizard({"data": "Wavefront", "reference": "Centroid", "rings": 3, "arms": 6})
        else:
            axis = np.linspace(-.8, .8, 5)
            zos.merit_add([{"type": "OPDX", "params": [0, w, 0, 1., x, y], "weight": 1.}
                           for w in (1, 2, 3) for x in axis for y in axis if np.hypot(x, y) <= 1.])
        rows = [r for r in zos.merit_rows() if r["type"] == "OPDX"]
        path = folder / f"{pattern}.zmx"
        zos.export_native(path)
        groups.append({"pattern": pattern, "zmx": zmx.decode_zmx_bytes(path.read_bytes()), "rows": rows})
    return groups


def record_options(zos, lens, base, folder):
    rows = []
    for f, (x, y, _) in enumerate(lens.fields, 1):
        sx, sy = np.max(np.abs(np.asarray(lens.fields)[:, :2]), axis=0)
        if lens.field_normalization != "rectangular":
            sx = sy = max(np.hypot(a, b) for a, b, _ in lens.fields)
        hx, hy = x / sx if sx else 0., y / sy if sy else 0.
        for wave in range(1 + len(lens.active_wavelengths)):
            for n in (2, 3, 5):
                for name in ("RWCE", "RWCH", "RWRE", "RWRH"):
                    rows.append([name, n, wave, [hx, hy], zos.operand(name, n, wave, [hx, hy])])
    analyses = []
    if base:
        for kind, name in enumerate(ZERNIKE):
            for vertex in (False, True):
                options = {"Field": len(lens.fields), "Wavelength": 1, "SampleSize": "S_32x32",
                           "MaximumNumberOfTerms": 231 if kind == 1 else 37, "ReferenceOBDToVertex": vertex}
                analyses.append([name, options, _numbers(zos._analysis_texts(name, [options])[0])])
        for kind in ("Fringe", "Standard", "Annular"):
            options = {"ZernikeCoefficientType": kind, "SampleSize": "S_32x32", "Coefficients": "1-8,11,22"}
            target = folder / "field.txt"
            zos.analysis("ZernikeCoefficientsVsField", options, target)
            text = _read_text_export(target)
            analyses.append(["ZernikeCoefficientsVsField", options, text[text.index("Field:"):].strip()])
    return {"rms": rows, "options": analyses}


def record(zos, variant):
    zos.build(prescription.normalize(variant.prescription()))
    if variant.after:
        variant.after(zos)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "lens.zmx"
        zos.export_native(path)
        text = zmx.decode_zmx_bytes(path.read_bytes())
        lens = zmx.parse_text(text)
        data = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "zmx": text,
                "analysis": [], "operands": [], "maps": []}
        if variant.case == "non_sequential":
            data["mode"] = str(zos.system.Mode)
        else:
            points = [(f, w) for f in range(1, len(lens.fields) + 1) for w in range(1, len(lens.active_wavelengths) + 1)]
            for name in ZERNIKE:
                settings = [{"Field": f, "Wavelength": w} for f, w in points]
                if variant.is_base:
                    f, w = points[-1]
                    settings.extend({"Field": f, "Wavelength": w, "SampleSize": f"S_{n}x{n}", "MaximumNumberOfTerms": terms}
                                    for n, terms in ((32, 11), (128, 37)))
                    settings.append({"Field": f, "Wavelength": w, "SampleSize": "S_128x128",
                                     "MaximumNumberOfTerms": 37, "ReferenceOBDToVertex": True})
                for options, listing in zip(settings, zos._analysis_texts(name, settings), strict=True):
                    data["analysis"].append([name, options, _numbers(listing)])
            samples = (1, 2, 3) if variant.is_base else (1,)
            for f, w in points:
                for samp in samples if (f, w) == points[-1] else (1,):
                    for typ in range(3):
                        for term in (-8, -7, -6, -5, -4, -3, -2, -1, 0, 1, 3, 4, 8, 11, 22, 37):
                            args = [samp, f, typ, 0.3, 0, 0]
                            value = zos.operand("ZERN", term, w, args)
                            data["operands"].append(["ZERN", term, w, args, value])
            if variant.is_base:
                for f, w in points:
                    for primary, exit_shape, tilt in ((False, False, False), (True, False, False), (False, True, False), (False, False, True)):
                        settings = {"Field": f, "Wavelength": w, "Sampling": "S_32x32", "ReferenceToPrimary": primary,
                                    "UseExitPupil": exit_shape, "RemoveTilt": tilt}
                        result = zos.analysis("WavefrontMap", settings, Path(folder) / "map.txt")
                        data["maps"].append([settings, result["grids"]])
            if variant.name == "sequential":
                data["opdx"] = record_opdx(zos, Path(folder))
            data.update(record_options(zos, lens, variant.is_base, Path(folder)))
    _save(variant.name, data)


def _save(name, data):
    DIRECTORY.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=DIRECTORY, delete=False) as dest:
        try:
            json.dump(data, dest, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            dest.close()
            os.replace(dest.name, DIRECTORY / f"{name}.json")
        finally:
            Path(dest.name).unlink(missing_ok=True)


def diffraction(zos, name):
    """记录 FFT/Huygens 网格、MTF 曲线及包围能量，两种 MTF 评价函数算法分别取值。"""
    info = zos.system_info()
    data = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "analyses": [], "operands": []}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        target = Path(folder) / "result.txt"
        for field in range(1, len(info["fields"]["items"])+1):
            for wave in range(len(info["wavelengths"])+1):
                for analysis, extra in (
                    ("FftPsf", {"SampleSize": "PsfS_32x32", "OutputSize": "PsfS_64x64"}),
                    ("FftMtf", {"SampleSize": "S_32x32"}),
                    ("HuygensPsf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32", "ImageDelta": 1.}),
                    ("HuygensMtf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32"}),
                    ("DiffractionEncircledEnergy", {"SampleSize": "S_32x32", "ShowDiffractionLimit": False}),
                ):
                    options = {"Field": field, "Wavelength": wave, **extra}
                    out = zos.analysis(analysis, options, target)
                    data["analyses"].append([analysis, options, out["grids"], out["series"], out["status"]])
                for op in ("MTFT", "MTFS", "MTFA", "MSWT", "MSWS", "MSWA"):
                    for grid in (0, 1):
                        args = [field, 20., grid, 0, 0, 0]
                        data["operands"].append([op, 1, wave, args, zos.operand(op, 1, wave, args)])
    _save(name+"-diffraction", data)


def diffraction_sampling(zos, name):
    """记录离轴采样收敛、复振幅、不同参考点与能量操作数，图像按规则稀疏保存。"""
    rows, operands = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        target = Path(folder) / "result.txt"

        def add(analysis, options):
            out = zos.analysis(analysis, options, target)
            for grid in out["grids"]:
                step = max(1, len(grid["values"])//64)
                grid["values"] = [r[::step] for r in grid["values"][::step]]
                grid["step"] *= step
            rows.append([analysis, options, out["grids"], out["series"], out["status"]])

        for n in (32, 64, 128):
            sample = f"S_{n}x{n}"
            for wave in (0, 1):
                selection = {"Field": 3, "Wavelength": wave}
                add("FftPsf", {**selection, "SampleSize": "Psf" + sample, "OutputSize": f"PsfS_{2*n}x{2*n}"})
                add("FftMtf", {**selection, "SampleSize": sample, "MaximumFrequency": 100.})
                add("HuygensPsf", {**selection, "PupilSampleSize": sample, "ImageSampleSize": "S_32x32", "ImageDelta": 1.})
            for op in ("MTFT", "MTFS", "MTFA", "MTFN", "MTFX", "MSWT", "MSWS", "MSWA", "MSWN", "MSWX"):
                for grid in (0, 1):
                    for kind in range(4 if op in ("MTFT", "MTFS", "MTFA") and grid == 1 else 1):
                        args = [3, 20., grid, kind, 0, 0]
                        level = n.bit_length()-5
                        operands.append([op, level, 1, args, zos.operand(op, level, 1, args)])
        for kind in ("Real", "Imaginary", "Phase", "SquareWave"):
            add("FftMtf", {"Field": 3, "Wavelength": 1, "Type": kind, "SampleSize": "S_32x32", "MaximumFrequency": 100.})
        for kind in ("Real", "Imaginary", "Linear"):
            add("FftPsf", {"Field": 3, "Wavelength": 1, "Type": kind, "SampleSize": "PsfS_32x32",
                           "OutputSize": "PsfS_32x32", "ImageDelta": 1.5, "Normalize": kind == "Linear"})
        for analysis in ("FftThroughFocusMtf", "FftMtfvsField", "DiffractionEncircledEnergy"):
            add(analysis, {})
        value = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "analyses": rows, "operands": operands}
    _save(name+"-sampling", value)


def energy_and_apodization(zos, name):
    """同一视场和波长取四种能量口径，另存可重放的照明变体。"""
    data = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "operands": [], "apodization": []}
    info = zos.system_info()
    for field in range(1, len(info["fields"]["items"])+1):
        for wave in range(len(info["wavelengths"])+1):
            for shape in range(1, 5):
                for op, value in (("DENC", .8), ("DENF", 10.)):
                    for reference in (0, 1, 2, 3, 4, 5):
                        args = [field, value, shape, reference, 1, 1.]
                        data["operands"].append([op, 1, wave, args, zos.operand(op, 1, wave, args)])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "pupil.zmx"
        if name == "sequential":
            for aperture, distance in (({"type": "gaussian", "factor": 1.}, "inf"), ({"type": "cosine_cubed"}, 500.)):
                raw = case_variants.base(name)
                raw["apodization"], raw["object"]["thickness"] = aperture, distance
                zos.build(prescription.normalize(raw))
                zos.export_native(path)
                rows = []
                for analysis, options in (("FftMtf", {"SampleSize": "S_64x64"}), ("FftPsf", {"SampleSize": "PsfS_64x64", "OutputSize": "PsfS_64x64"})):
                    options.update(Field=1, Wavelength=1)
                    out = zos.analysis(analysis, options, path.with_suffix(".txt"))
                    rows.append([analysis, options, out["grids"], out["series"]])
                data["apodization"].append([aperture, zmx.decode_zmx_bytes(path.read_bytes()), rows])
    _save(name+"-energy", data)


def grouped_zernike(zos, name):
    rows = [{"type": "ZERN", "params": [term, 1, 1, 3, kind, .3, 0, 0], "weight": 1.}
            for kind in (0, 1, 2) for term in (3, 8, 22, 4, 37)]
    zos.merit_clear()
    zos.merit_add(rows)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "group.zmx"
        zos.export_native(path)
        value = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(),
                 "rows": zos.merit_rows(), "zmx": zmx.decode_zmx_bytes(path.read_bytes())}
    _save(name+"-zernike-rows", value)


def variant_diffraction(zos, name):
    """保留各变体每个视场、波长的 FFT/Huygens/能量稀疏网格和曲线，记录抽取步长。"""
    result = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "analyses": [], "series_step": 10}
    info = zos.system_info()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        target = Path(folder) / "analysis.txt"
        for field in range(1, len(info["fields"]["items"])+1):
            for wave in range(len(info["wavelengths"])+1):
                for analysis, options in (
                    ("FftPsf", {"SampleSize": "PsfS_32x32", "OutputSize": "PsfS_64x64"}),
                    ("FftMtf", {"SampleSize": "S_32x32"}),
                    ("HuygensPsf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32", "ImageDelta": 1.}),
                    ("HuygensMtf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32"}),
                    ("DiffractionEncircledEnergy", {"SampleSize": "S_32x32", "ShowDiffractionLimit": False}),
                ):
                    options.update(Field=field, Wavelength=wave)
                    out = zos.analysis(analysis, options, target)
                    for grid in out["grids"]:
                        step = max(1, len(grid["values"])//16)
                        grid["values"] = [r[::step] for r in grid["values"][::step]]
                        grid["step"] *= step
                    for series in out["series"]:
                        series["x"] = series["x"][::10]
                        series["y"] = {k: v[::10] for k, v in series["y"].items()}
                    result["analyses"].append([analysis, options, out["grids"], out["series"], out["status"]])
    _save(name+"-diffraction", result)


def energy_sampling(zos, name):
    """同一口径 32/64/128 方格下的能量和 STRH。"""
    data = {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(), "operands": []}
    for level in (1, 2, 3):
        for field in (1, 3):
            for wave in (0, 1):
                for op, target in (("DENF", 10.), ("DENC", .8)):
                    for shape in range(1, 5):
                        args = [field, target, shape, 0, 1, 1.]
                        data["operands"].append([op, level, wave, args, zos.operand(op, level, wave, args)])
                args = [field, 0, 0, 0, 0, 0]
                data["operands"].append(["STRH", level, wave, args, zos.operand("STRH", level, wave, args)])
    _save(name+"-energy-sampling", data)


def codev_mtf():
    """以 CODE V 的文本 MTF 表交叉核对，不参与 OpticStudio 真值判定。"""
    import re

    from bench_codev import CodeV

    path = (case_variants.CASES / "sequential.zmx").resolve()
    lens = zmx.parse(path)
    macro = Path("C:/CodeV/macro/zemaxos_to_cv.seq")
    values, import_errors = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, CodeV(Path(folder), 70) as cv:
        cv.command(f'in "{macro}" "{path}"')
        for surface in lens.surfaces[1:-1]:
            for key, expected in (("CUY", surface.curvature), ("THI", surface.thickness)):
                error = cv.number(f"({key} S{surface.index})")-expected
                if abs(error) > 1e-9:
                    raise ValueError("CODE V imported a different lens")
                import_errors.append([surface.index, key, error])
        listing = cv.command("mtf; mfr 60; ifr 20; cht fre n; go")
        field = None
        for line in listing.splitlines():
            if match := re.search(r"FIELD (\d+) \(ANG\)", line):
                field = int(match[1])
            if field and re.fullmatch(r"\s*(?:0|20|40|60)(?:\s+\.?\d+\.?(?:\d+)?){3,5}\s*", line):
                row = list(map(float, line.split()))
                if len(row) in (4, 6):
                    values.append([field, row[0], row[-2] if len(row) == 6 else row[-1], row[-1]])
    if len(values) != 12:
        raise ValueError("incomplete CODE V MTF listing")
    _save("sequential-codev", {"source": "CODE V 2026 COM", "date": date.today().isoformat(), "commands": ["mtf", "mfr 60", "ifr 20", "cht fre n", "go"],
                               "import_errors": import_errors, "columns": ["field", "cycles_per_mm", "radial", "tangential"], "data": values})

def posed(zos, variant):
    """存同一份带姿态原生镜头上的七种波动分析，按实测视场、波长及复色回放。"""
    zos.build(prescription.normalize(variant.prescription()))
    if variant.after:
        variant.after(zos)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "lens.zmx"
        zos.export_native(path)
        native = zmx.decode_zmx_bytes(path.read_bytes())
        lens = zmx.parse_text(native)
        rows = []
        for field in range(1, len(lens.fields)+1):
            for wave in range(len(lens.active_wavelengths)+1):
                selected = {"Field": field, "Wavelength": wave}
                settings = [
                    ("FftPsf", {"SampleSize": "PsfS_32x32", "OutputSize": "PsfS_64x64"}),
                    ("FftMtf", {"SampleSize": "S_32x32"}),
                    ("HuygensPsf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32", "ImageDelta": 1.}),
                    ("HuygensMtf", {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32"}),
                ]
                if wave:
                    settings.append(("WavefrontMap", {"Sampling": "S_32x32"}))
                    for kind in ZERNIKE[:2]:
                        options = dict(selected, SampleSize="S_32x32", MaximumNumberOfTerms=37)
                        listing, = zos._analysis_texts(kind, [options])
                        rows.append([kind, options, {"text": _numbers(listing)}])
                for name, extra in settings:
                    options = selected | extra
                    out = zos.analysis(name, options, path.with_suffix(".txt"))
                    rows.append([name, options, {k: out[k] for k in ("status", "grids", "series")}])
        _save(variant.name+"-posed", {"source": "OpticStudio 24.1 ZOS-API", "date": date.today().isoformat(),
                                     "zmx": native, "analyses": rows})
