"""通过公开 ZOS-API 记录近轴高斯光束分析文本和逐面双精度操作数。"""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

import case_variants
from record_rays import _save
from rtc import zmx
from saos import prescription
from saos.backend.zos import _read_text_export

DEST = case_variants.CASES.parent / "rtc" / "beams"
NAMES = ("sequential", "iris", "reflective", "folded", "mixed", "non_sequential",
         "reflective_biconic", "reflective_toroidal", "folded_finite")
OPERANDS = ("GBPS", "GBPW", "GBPP", "GBPR", "GBPD", "GBPZ")


def run_analysis(analysis, name):
    analysis.Apply()
    deadline = time.monotonic() + 120.
    while analysis.IsRunning():
        if time.monotonic() >= deadline:
            analysis.Terminate()
            raise TimeoutError(f"{name} exceeded 120 s")
        time.sleep(.05)


def record(zos, names):
    if unknown := set(names).difference(NAMES):
        raise ValueError(f"unknown beams cases: {sorted(unknown)}")
    DEST.mkdir(parents=True, exist_ok=True)
    for name in names or NAMES:
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            data = {"source": "OpticStudio 24.1.0 ZOS-API", "case": name}
            native = case_variants.CASES / f"{name}.zmx"
            if native.exists():
                zos.load(native)
            else:
                raw = next(v for v in (*case_variants.ALL, *case_variants.GEOMETRY) if v.name == name).prescription()
                zos.build(prescription.normalize(raw))
                native = folder / f"{name}.zmx"
                zos.export_native(native)
                data["zmx"] = zmx.decode_zmx_bytes(native.read_bytes())
            lens = zmx.parse(native)
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.ParaxialGaussianBeam)
            data["available"] = run is not None
            if run is not None:
                path = folder / "report.txt"
                try:
                    run_analysis(run, "ParaxialGaussianBeam")
                    if not run.GetResults().GetTextFile(str(path)):
                        raise RuntimeError("ParaxialGaussianBeam text export failed")
                    report = _read_text_export(path)
                    data["report"] = report[report.index("Data for"):].splitlines()
                finally:
                    run.Close()
                rows = []
                for wave, waist, offset, m2 in ((0, .05, 0., 1.), (1, .13, 4.5, 2.25),
                                                (len(lens.active_wavelengths), .021, -9., 1.7)):
                    for axis in (0, 1):
                        for surface in range(len(lens.surfaces)):
                            args = [surface, wave, axis, waist, offset, m2]
                            rows.append([args, [zos.operand(op, surface, wave, args[2:]) for op in OPERANDS]])
                data.update(columns=OPERANDS, rows=rows)
            _save(DEST / f"{name}.json", data)
            print(f"[beams {name}] recorded", flush=True)
