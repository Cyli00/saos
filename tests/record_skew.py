"""从公开 ZOS-API 录制偏斜高斯束文本及各表面、视场、波长的操作数。"""

import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import case_variants
from record_rays import _save
from rtc import zmx
from saos import prescription
from saos.backend.zos import _read_text_export

DEST = case_variants.CASES.parent / "rtc" / "beams2" / "skew"
NAMES = ("sequential", "iris", "reflective", "folded", "sequential_reverse", "folded_finite",
         "reflective_biconic", "mixed", "non_sequential", "sequential_plane", "sequential_thin_lens")
OPERANDS = ("GBSS", "GBSW", "GBSP", "GBSR", "GBSD")


def _report(zos, path):
    run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.SkewGaussianBeam)
    if run is None:
        return None
    try:
        run.Apply()
        deadline = time.monotonic() + 120.
        while run.IsRunning():
            if time.monotonic() >= deadline:
                run.Terminate()
                raise TimeoutError("SkewGaussianBeam exceeded 120 s")
            time.sleep(.05)
        if not run.GetResults().GetTextFile(str(path)):
            raise RuntimeError("SkewGaussianBeam text export failed")
        text = _read_text_export(path)
        return text[text.index("Data for"):].splitlines()
    finally:
        run.Close()


def record(zos, names=()):
    if unknown := set(names).difference(NAMES):
        raise ValueError(f"unknown skew Gaussian cases: {sorted(unknown)}")
    DEST.mkdir(exist_ok=True, parents=True)
    for name in names or NAMES:
        with TemporaryDirectory() as folder:
            native = Path(folder) / f"{name}.zmx"
            source = case_variants.CASES / native.name
            data = {"source": "OpticStudio 24.1.0 ZOS-API", "case": name}
            if source.is_file():
                shutil.copyfile(source, native)
            elif name in ("sequential_plane", "sequential_thin_lens"):
                raw = case_variants.base("sequential")
                middle = ({"material": "N-BK7"} if name == "sequential_plane" else
                          {"type": "Paraxial", "focal_length": 80.})
                raw["surfaces"] = [{"thickness": 10., "stop": True}, {**middle, "thickness": 7.}, {"thickness": 11.}]
                zos.build(prescription.normalize(raw))
                zos.export_native(native)
                data["zmx"] = zmx.decode_zmx_bytes(native.read_bytes())
            else:
                variant = next(v for v in (*case_variants.ALL, *case_variants.GEOMETRY) if v.name == name)
                zos.build(prescription.normalize(variant.prescription()))
                if variant.after:
                    variant.after(zos)
                zos.export_native(native)
                data["zmx"] = zmx.decode_zmx_bytes(native.read_bytes())
            zos.load(native)
            report = _report(zos, Path(folder) / "report.txt")
            data["available"] = report is not None
            if report is not None:
                lens = zmx.parse(native)
                data.update(report=report, columns=OPERANDS)
                rows = []
                last_wave = len(lens.active_wavelengths)
                last_field = len(lens.fields)
                image = lens.surfaces[-1].index
                for start, wave, field, offset, waist in ((1, 0, 1, 0., .05), (1, 1, last_field, 4.5, .13),
                                                         (2, last_wave, last_field, -3., .021)):
                    for end in range(start, image + 1):
                        for signed_waist in (waist, -waist):
                            args = [start, end, wave, field, offset, signed_waist]
                            rows.append([args, [zos.operand(op, start, end, args[2:]) for op in OPERANDS]])
                data["rows"] = rows
                if name == "sequential_reverse":
                    data["asymmetric"] = [
                        {"surface": end,
                         "x": [zos.operand(op, 1, end, [1, last_field, 4.5, -.073]) for op in OPERANDS],
                         "y": [zos.operand(op, 1, end, [1, last_field, 4.5, .13]) for op in OPERANDS]}
                        for end in range(1, image + 1)]
                    data["asymmetric_input"] = {"start": 1, "wave": 1, "field": last_field, "waist_distance": 4.5,
                                                "waist_x": .073, "waist_y": .13}
                if name in ("folded", "folded_finite"):
                    data["plane_mirror"] = []
                    for change in (0., -1e-8, -1e-9, -1e-10, -1e-11, -1e-12, -1e-13,
                                   1e-13, 1e-12, 1e-11, 1e-10, 1e-9, 1e-8):
                        waist = .13 * (1. + change)
                        data["plane_mirror"].append([waist, *(zos.operand("GBSR", 1, surface, [1, 2, 4.5, waist])
                                                              for surface in (2, 3))])
                if name == "sequential":
                    data["defaults"] = []
                    for start, end, wave, field, waist in ((0, 2, 2, 1, .05), (2, 1, 2, 1, .05), (4, 4, 2, 1, .05),
                                                          (2, 0, 2, 1, .05), (-1, 1, 2, 1, .05), (10, 2, 2, 1, .05),
                                                          (1, 9, 2, 1, .05), (1, -1, 2, 1, .05), (1, 1, 0, 0, .05),
                                                          (1, 1, 99, 99, .05), (1, 1, -1, -1, .05), (1, 1, 3.6, 2.7, .05),
                                                          (1, 1, 2, 1, 0.)):
                        args = [start, end, wave, field, 0., waist]
                        data["defaults"].append([args, [zos.operand(op, start, end, args[2:]) for op in OPERANDS]])
            _save(DEST / f"{name}.json", data)
            print(f"[skew {name}] recorded", flush=True)
