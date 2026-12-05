"""记录非偏振 POP 的两份正交入射态与同面操作数。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from record_beams import run_analysis
from record_pop import DEST, _copy, _lens, _operands, _settings
from record_rays import _save


def record(zos):
    destination = DEST / "unpolarized"
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder:
        native = _lens("sequential", Path(folder))
        zos.load(native)
        zos.system.SystemData.Polarization.Unpolarized = True
        popdir = Path(zos.app.POPDir)
        prefix = f"rtc-{uuid4().hex}"
        run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
        try:
            cfg = run.GetSettings().__implementation__
            _settings(zos, cfg, "sequential")
            cfg.UsePolarization, cfg.SeparateXY = True, True
            cfg.SaveOutputBeam, cfg.SaveBeamAtAllSurfaces = True, True
            cfg.OutputBeamFile = prefix+".zbf"
            data = {"source": "OpticStudio 24.1.0 physical optics propagation", "case": "sequential",
                    "source_waists": [.5, .5], "receiver_waists": [.25, .25], "independent_input": True,
                    "wave": 2, "input_power": 1., "separate_xy": True, "surfaces": []}
            for i in (1, 4):
                cfg.EndSurface.SetSurfaceNumber(i)
                if not cfg.SaveTo(str(native.with_suffix(".CFG"))):
                    raise RuntimeError("could not save unpolarized POP settings")
                run_analysis(run, f"Unpolarized POP S{i}")
                row = {"surface": i, "header": list(run.GetResults().HeaderData.Lines), "fields": {}}
                for state, ending in (("aggregate", ""), ("plus", f"_{i:04d}"), ("minus", f"_{i:04d}_2")):
                    target = f"s{i}.zbf" if state == "aggregate" else f"s{i}_{state}.zbf"
                    _copy(popdir / f"{prefix}{ending}.zbf", destination / target)
                    row["fields"][state] = target
                print(i, row["fields"], flush=True)
                row.update(_operands(zos, i))
                data["surfaces"].append(row)
            _save(destination / "truth.json", data)
        finally:
            try:
                run.Close()
            finally:
                for file in popdir.glob(prefix+"*"):
                    file.unlink()
