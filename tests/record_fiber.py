"""通过公开 ZOS-API 录制单模耦合分析和 FICL、FICP 的双精度值。"""

import re
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from case_variants import CASES
from record_beams import run_analysis
from record_rays import _save
from rtc import zmx
from saos.backend.zos import _read_text_export


DEST = CASES.parent / "rtc" / "beams2" / "fiber"
NAMES = ("sequential_finite", "sequential_apodized", "sequential", "folded", "iris", "reflective", "mixed", "non_sequential")


def _lens(folder, name):
    path = folder / f"{name}.zmx"
    if name == "sequential_apodized":
        raw = zmx.decode_zmx_bytes((CASES / "sequential.zmx").read_bytes())
        path.write_bytes(re.sub(r"(?m)^GFAC [^\r\n]+", "GFAC 0.5 1", raw).encode("utf-16"))
    elif name == "sequential_finite":
        raw = zmx.decode_zmx_bytes((CASES / "sequential.zmx").read_bytes())
        parts = re.split(r"(?=^SURF \d+)", raw, flags=re.M)
        for i, part in enumerate(parts):
            if part.startswith("SURF 0\n") or part.startswith("SURF 0\r"):
                parts[i] = re.sub(r"(?m)^  DISZ [^\r\n]+", "  DISZ 200", part)
            elif part.startswith("SURF 3\n") or part.startswith("SURF 3\r"):
                parts[i] = re.sub(r"(?m)^  MAZH [^\r\n]+[\r\n]+", "",
                                  re.sub(r"(?m)^  DISZ [^\r\n]+", "  DISZ 197.4172558387917", part))
        path.write_bytes("".join(parts).encode("utf-16"))
    else:
        copyfile(CASES / f"{name}.zmx", path)
    return path


def _report(zos, folder):
    analysis = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.FiberCouplingSettings)
    if analysis is None:
        return None
    try:
        run_analysis(analysis, "SingleModeFiberCoupling")
        path = folder / "fiber.txt"
        if not analysis.GetResults().GetTextFile(str(path)):
            raise RuntimeError("fiber report export failed")
        return [s for s in _read_text_export(path).splitlines() if s.strip() and not s.startswith(("File :", "Date :"))]
    finally:
        analysis.Close()


def _inputs(name, lens):
    wave = lens.primary_wave
    if name == "sequential_finite":
        for sampling in range(1, 5):
            for column in range(6):
                yield [sampling, wave, 1, 0, .02, .02, column, 0]
    for sampling in (1, 2):
        for column in range(6):
            yield [sampling, wave, 1, 1, .1, .1, column, 0]
        for column in (1, 3, 5):
            yield [sampling, wave, 1, 1, .1, .1, column, 1]
    for field, pol, ignore in ((len(lens.fields), 0, 1), (1, 1, 1), (1, 0, 0)):
        for wave in {1, lens.primary_wave}:
            yield [1, wave, field, ignore, .1, .15, 0, pol]


def _pop(zos, path, lens):
    a = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
    try:
        settings = a.GetSettings().__implementation__
        settings.ComputeFiberCouplingIntegral = True
        settings.EndSurface.UseImageSurface()
        if not settings.SaveTo(str(path.with_suffix(".CFG"))):
            raise RuntimeError("POP settings export failed")
        run_analysis(a, "PhysicalOpticsPropagation")
        return {
            "input_waist": [settings.GetParameterValue(i) for i in (0, 1)],
            "fiber_waist": [settings.GetFiberParameterValue(i) for i in (0, 1)],
            "sampling": str(settings.XSampling),
            "report": list(a.GetResults().HeaderData.Lines),
            "FICP": [zos.operand("FICP", 0, lens.primary_wave, [i, 1]) for i in range(7)],
            "POPD": [zos.operand("POPD", 0, lens.primary_wave, [1, i]) for i in range(3)],
        }
    finally:
        a.Close()


def _record_reference(zos, folder, native):
    raw = zmx.decode_zmx_bytes(native.read_bytes())
    rows = []
    for reference in (0, 1, 2):
        path = folder / "fiber_reference.zmx"
        path.write_bytes(re.sub(r"(?m)^HYPR [012]", f"HYPR {reference}", raw).encode("utf-16"))
        zos.load(path)
        for samp in (3, 4):
            for receiver in (.02, .1):
                values = [zos.operand("FICL", samp, 2, [1, 0, .02, receiver, col, 0]) for col in (3, 5)]
                rows.append([reference, 16 << samp, receiver, *values])
    _save(DEST / "huygens_reference.json", {"source": "OpticStudio 24.1.0 ZOS-API", "case": "sequential_finite",
                                             "columns": ["HYPR", "sampling", "receiver_na", "real", "imag"], "rows": rows})


def _record_clipping(zos, folder):
    raw = zmx.decode_zmx_bytes((CASES / "iris.zmx").read_bytes())
    rows = []
    for dx, width, height in ((.5, 2.6, 2.2), (-.5, 2.6, 2.2), (0., 2., 2.), (0., 2.6, 2.2)):
        path = folder / "iris_clipping.zmx"
        variant = re.sub(r"(?m)^  OBDC .*", f"  OBDC {dx} 0", raw)
        variant = re.sub(r"(?m)^  SQAP .*", f"  SQAP {width} {height} 0", variant)
        path.write_bytes(variant.encode("utf-16"))
        zos.load(path)
        for samp in (1, 2):
            for na in (.03, .1, .2):
                values = [zos.operand("FICL", samp, 2, [1, 1, .1, na, col, 0]) for col in (3, 5)]
                rows.append([dx, width, height, 16 << samp, na, *values])
    _save(DEST / "iris_clipping.json", {"source": "OpticStudio 24.1.0 ZOS-API", "case": "iris", "surface": 7,
                                        "columns": ["dx", "half_x", "half_y", "sampling", "receiver_na", "real", "imag"],
                                        "rows": rows})


def record(zos, names):
    if unknown := set(names).difference(NAMES):
        raise ValueError(f"unknown fiber cases: {sorted(unknown)}")
    DEST.mkdir(parents=True, exist_ok=True)
    for name in names or NAMES:
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            native = _lens(folder, name)
            zos.load(native)
            data = {"source": "OpticStudio 24.1.0 ZOS-API", "case": name, "report": _report(zos, folder)}
            if name in ("sequential_finite", "sequential_apodized"):
                data["zmx"] = zmx.decode_zmx_bytes(native.read_bytes())
            if data["report"] is not None:
                lens = zmx.parse(native)
                data["FICL"] = [[args, zos.operand("FICL", *args[:2], args[2:])] for args in _inputs(name, lens)]
                data["FICP"] = [[i, zos.operand("FICP", 0, lens.primary_wave, [i, 1])] for i in range(7)]
                if name == "sequential_finite":
                    data["POP"] = _pop(zos, native, lens)
            _save(DEST / f"{name}.json", data)
            if name == "sequential_finite":
                _record_reference(zos, folder, native)
            if name == "iris":
                _record_clipping(zos, folder)
            print(f"[fiber {name}] recorded", flush=True)
