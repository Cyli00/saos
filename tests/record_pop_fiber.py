"""从同一公开 POP 分析导出复场分量、导模输入及 FICP 的七列真值。"""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np

from case_variants import CASES
from record_beams import run_analysis
from record_fiber import _lens
from record_rays import _save

DEST = CASES.parent / "rtc" / "beams2" / "pop"


def _grid(run, settings, component):
    import System

    settings.DataType = System.Enum.Parse(settings.DataType.GetType(), component)
    run_analysis(run, f"POP {component}")
    results = run.GetResults()
    if results.NumberOfDataGrids != 1:
        raise RuntimeError(f"POP {component} did not expose one data grid")
    grid = results.GetDataGrid(0)
    return np.asarray(grid.Values).tolist(), [grid.MinX, grid.MinY, grid.Dx, grid.Dy], list(results.HeaderData.Lines)


def record(zos):
    DEST.mkdir(parents=True, exist_ok=True)
    for name, waists, polarized in (("narrow", (.01, .01), False), ("wide", (4., 2.5), False),
                                    ("polarized", (4., 2.5), True), ("separate_xy", (.18, .8), False)):
        with TemporaryDirectory() as folder:
            path = _lens(Path(folder), "sequential_finite")
            zos.load(path)
            if polarized:
                pol = zos.system.SystemData.Polarization
                pol.Unpolarized = False
                pol.Jx, pol.Jy, pol.XPhase, pol.YPhase = .8, .6, 0., 37.
            if name == "separate_xy":
                for i in (1, 2, 3):
                    surface = zos.system.LDE.GetSurfaceAt(i)
                    surface.Radius, surface.Material = float("inf"), ""
            beam_file = Path(zos.app.POPDir) / f"rtc-{uuid4().hex}.ZBF" if name in ("polarized", "separate_xy") else None
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
            try:
                cfg = run.GetSettings().__implementation__
                cfg.ComputeFiberCouplingIntegral = True
                cfg.EndSurface.UseImageSurface()
                cfg.UsePolarization = polarized
                cfg.IgnoreFiberPolarization = True
                if name == "separate_xy":
                    cfg.SeparateXY = True
                    cfg.XWidth, cfg.YWidth = 4., 8.
                    cfg.SetParameterValue(0, .1)
                    cfg.SetParameterValue(1, 1.)
                if beam_file is not None:
                    cfg.OutputBeamFile = beam_file.name
                    cfg.SaveOutputBeam, cfg.SaveBeamAtAllSurfaces = True, False
                for k, waist in enumerate(waists):
                    cfg.SetFiberParameterValue(k, waist)
                cfg.ZeroPhaseLevel = 0.
                if not cfg.SaveTo(str(path.with_suffix(".CFG"))):
                    raise RuntimeError("POP settings export failed")
                data = {"source": "OpticStudio 24.1.0 public ZOS-API", "lens": "sequential_finite", "name": name,
                        "receiver_waists": list(waists), "wavelength_mm": .0005876,
                        "source_waists": [cfg.GetParameterValue(i) for i in (0, 1)],
                        "peak_irradiance": cfg.PeakIrradiance}
                output = {}
                for channel in ("EX", "EY") if polarized else ("",):
                    for kind in ("Irradiance", "Phase"):
                        values, grid, header = _grid(run, cfg, channel + kind)
                        output[channel + kind] = values
                if beam_file is not None:
                    with TemporaryDirectory(dir=DEST) as staging:
                        target = Path(staging) / f"{name}.zbf"
                        shutil.copyfile(beam_file, target)
                        target.replace(DEST / target.name)
                if name == "separate_xy":
                    data["input_power"] = zos.operand("POPD", 1, 2, [1, 3])
                data.update(fields=output, grid=grid, header=header,
                            FICP=[zos.operand("FICP", 0, 2, [i, 1]) for i in range(7)],
                            POPD=[zos.operand("POPD", 0, 2, [1, i]) for i in range(11)])
                if polarized:
                    data["data_inputs"] = [[v, zos.operand("FICP", 0, 2, [v, 1])]
                                           for v in (-3., -.51, -.49, .49, .5, 1.49, 1.5, 2.7, 5.51, 6.49, 6.5, 8.)]
                _save(DEST / f"{name}.json", data)
                print(f"[POP {name}] recorded", flush=True)
            finally:
                try:
                    run.Close()
                finally:
                    if beam_file is not None:
                        beam_file.unlink(missing_ok=True)
