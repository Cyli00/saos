"""逐一对照六个原生案例的 POP 终面场和 FICP 操作数。"""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from record_beams import run_analysis
from record_fiber import _lens
from record_pop_fiber import DEST
from record_rays import _save
from rtc import zmx
from saos.backend.zos import _read_text_export

NAMES = ("sequential", "iris", "reflective", "reflective_wide", "folded", "mixed", "non_sequential")


def record(zos, names=()):
    if unknown := set(names).difference(NAMES):
        raise ValueError(f"unknown POP cases: {sorted(unknown)}")
    output = DEST / "cases"
    output.mkdir(parents=True, exist_ok=True)
    for name in names or NAMES:
        with TemporaryDirectory() as directory:
            native = _lens(Path(directory), "reflective" if name == "reflective_wide" else name)
            zos.load(native)
            data = {"source": "OpticStudio 24.1.0 public ZOS-API", "case": name}
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
            if run is None:
                data.update(available=False, reason="PhysicalOpticsPropagation returned no analysis")
                _save(output / f"{name}.json", data)
                continue
            beam = Path(zos.app.POPDir) / f"rtc-{uuid4().hex}.ZBF"
            try:
                cfg = run.GetSettings().__implementation__
                wave = zmx.parse(native).primary_wave
                cfg.StartSurface.SetSurfaceNumber(1)
                cfg.EndSurface.UseImageSurface()
                cfg.Wavelength.SetWavelengthNumber(wave)
                cfg.Field.SetFieldNumber(1)
                cfg.ComputeFiberCouplingIntegral = True
                cfg.UsePolarization, cfg.IgnoreFiberPolarization = False, True
                cfg.UseTotalPower, cfg.TotalPower = True, 1.
                source_waist, input_width = (20., 100.) if name == "reflective_wide" else (.5, 4.)
                cfg.XWidth, cfg.YWidth = input_width, input_width
                for axis in (0, 1):
                    cfg.SetParameterValue(axis, source_waist)
                    cfg.SetFiberParameterValue(axis, .25)
                cfg.OutputBeamFile = beam.name
                cfg.SaveOutputBeam, cfg.SaveBeamAtAllSurfaces = True, False
                if not cfg.SaveTo(str(native.with_suffix(".CFG"))):
                    raise RuntimeError("failed to save POP settings")
                run_analysis(run, f"POP {name}")
                res = run.GetResults()
                data.update(available=True, wave=wave, field=1, source_waist=source_waist, input_power=cfg.TotalPower,
                            input_width=input_width, receiver_waists=[.25, .25], grids=int(res.NumberOfDataGrids),
                            header=list(res.HeaderData.Lines))
                if beam.is_file():
                    with TemporaryDirectory(dir=output) as stage:
                        target = Path(stage) / f"{name}.zbf"
                        shutil.copyfile(beam, target)
                        target.replace(output / target.name)
                    data["zbf"] = f"{name}.zbf"
                else:
                    report = Path(directory) / "status.txt"
                    if res.GetTextFile(str(report)):
                        data["status"] = [line for line in _read_text_export(report).splitlines() if line.strip()
                                          and not line.startswith(("File :", "Date :"))][-12:]
                data["FICP"] = [zos.operand("FICP", 0, wave, [i, 1]) for i in range(7)]
                data["POPD"] = [zos.operand("POPD", 0, wave, [1, i]) for i in range(4)]
                if name == "sequential":
                    data["field_inputs"] = [[field, zos.operand("FICP", 0, wave, [0, field])]
                                            for field in (0., .5, 1., 1.49, 1.5, 2., 2.7, 3.)]
                _save(output / f"{name}.json", data)
                print(f"[POP case {name}] recorded", flush=True)
            finally:
                try:
                    run.Close()
                finally:
                    beam.unlink(missing_ok=True)
