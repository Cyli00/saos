"""以公开 ZOS-API 保存各面 POP 复场、功率、光纤重叠及像元读数。"""

import re
import shutil
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from case_variants import CASES
from record_beams import run_analysis
from record_rays import _save
from rtc import zmx

DEST = CASES.parent / "rtc" / "pop"
NAMES = ("sequential", "focusing", "singlet", "space", "polarized", "sequential_jones", "singlet_jones",
         "sources", "controls", "unpolarized")
DATA = (*range(14), *range(21, 36), 40, 41, 42, 50, 51, 52, *range(60, 64))


def _lens(name, folder):
    original = CASES / "sequential.zmx"
    native = folder / (name + ".zmx")
    name = name.removesuffix("_jones")
    if name in ("sequential", "polarized"):
        shutil.copyfile(original, native)
    else:
        raw = zmx.decode_zmx_bytes(original.read_bytes())
        blocks = re.split(r"(?=^SURF \d+)", raw, flags=re.M)
        for j in (1, 2, 3):
            i = next(i for i, s in enumerate(blocks) if s.startswith(f"SURF {j}\r") or s.startswith(f"SURF {j}\n"))
            if name == "singlet" and j == 1:
                continue
            s = re.sub(r"(?m)^  (?:GLAS|MAZH) [^\r\n]*[\r\n]+", "", blocks[i])
            if name != "singlet" or j == 3:
                s = re.sub(r"(?m)^  CURV [^\r\n]*", '  CURV 0 0 0 0 0 ""', s)
            gap = {"focusing": (10., 25., 25.), "space": (2., 100., 2000.), "singlet": (4., 47.5, 4.)}[name][j-1]
            s = re.sub(r"(?m)^  DISZ [^\r\n]*", f"  DISZ {gap}", s)
            if j == 2 and name == "focusing":
                s = s.replace("TYPE STANDARD", "TYPE PARAXIAL\n  PARM 1 50\n  PARM 2 1")
            blocks[i] = s
        native.write_bytes("".join(blocks).encode("utf-16"))
    return native


def _settings(zos, cfg, name):
    import System

    cfg.StartSurface.SetSurfaceNumber(1)
    cfg.Wavelength.SetWavelengthNumber(2)
    cfg.Field.SetFieldNumber(1)
    cfg.BeamType = System.Enum.Parse(cfg.BeamType.GetType(), "GaussianWaist")
    cfg.XSampling = System.Enum.Parse(cfg.XSampling.GetType(), "S_32x32")
    cfg.YSampling = cfg.XSampling
    cfg.UseTotalPower, cfg.TotalPower = True, 1.
    cfg.XWidth, cfg.YWidth = 4., 4.
    cfg.SetParameterValue(0, .5)
    cfg.SetParameterValue(1, .5)
    cfg.ComputeFiberCouplingIntegral = True
    cfg.UsePolarization, cfg.IgnoreFiberPolarization = name == "polarized" or name.endswith("_jones"), True
    cfg.SeparateXY = cfg.UsePolarization
    if cfg.UsePolarization:
        if name == "polarized":
            cfg.SetParameterValue(1, .3)
        pol = zos.system.SystemData.Polarization
        pol.Unpolarized = False
        pol.Jx, pol.Jy, pol.XPhase, pol.YPhase = .8, .6, 0., 37.
    cfg.ZeroPhaseLevel = 0.
    cfg.SetFiberParameterValue(0, .25)
    cfg.SetFiberParameterValue(1, .25)


def _copy(source, target):
    with TemporaryDirectory(dir=target.parent) as stage:
        staged = Path(stage) / target.name
        shutil.copyfile(source, staged)
        staged.replace(target)


def _operands(zos, surf):
    rows = []
    for code in DATA:
        if code in (27, 28):
            values = (0, 1, 2, 3)
        elif code == 29:
            values = (0, 1)
        elif 40 <= code <= 42:
            values = (0., .1, .25)
        elif 50 <= code <= 52:
            values = (0., .5, .9, 1.)
        else:
            values = (0.,)
        for extra in values:
            rows.append([code, extra, zos.operand("POPD", surf, 2, [1, code, extra])])
    pixels = [[code, pixel, zos.operand("POPI", surf, 2, [1, code, pixel])]
              for code in range(10) for pixel in (0, 1, 528, 529, 530, 561, 1023)]
    return {"POPD": rows, "POPI": pixels, "FICP": [zos.operand("FICP", surf, 2, [i, 1]) for i in range(7)]}


def record(zos, names=()):
    if unknown := set(names).difference(NAMES):
        raise ValueError(f"unknown POP cases: {sorted(unknown)}")
    for name in names or NAMES:
        if name == "unpolarized":
            from record_pop_unpolarized import record as record_unpolarized

            record_unpolarized(zos)
            continue
        if name == "controls":
            record_controls(zos)
            continue
        if name == "sources":
            from record_pop_sources import record_sources

            record_sources(zos)
            continue
        out = DEST / name
        out.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory() as directory:
            native = _lens(name, Path(directory))
            if name in ("focusing", "space", "singlet"):
                _copy(native, out / native.name)
            zos.load(native)
            defaults = [zos.operand("POPD", 0, 2, [1, code]) for code in (3, 4)]
            default_pixel = zos.operand("POPI", 0, 2, [1, 0, 0])
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
            beam = Path(zos.app.POPDir) / f"rtc-{uuid4().hex}.ZBF"
            try:
                cfg = run.GetSettings().__implementation__
                _settings(zos, cfg, name)
                cfg.OutputBeamFile = beam.name
                cfg.SaveOutputBeam, cfg.SaveBeamAtAllSurfaces = True, False
                summary = {"source": "OpticStudio 24.1.0 public ZOS-API", "case": name, "defaults": defaults,
                           "default_popi": default_pixel,
                           "source_waists": [.5, .3 if name == "polarized" else .5], "input_power": 1.,
                           "widths": [4., 4.], "wave": 2, "field": 1, "receiver_waists": [.25, .25],
                           "surfaces": []}
                if cfg.UsePolarization:
                    summary["jones_xy_phase_deg"] = [.8, .6, 0., 37.]
                    summary["separate_xy"] = True
                for surf in range(1, 5):
                    cfg.EndSurface.SetSurfaceNumber(surf)
                    if not cfg.SaveTo(str(native.with_suffix(".CFG"))):
                        raise RuntimeError("could not save POP settings")
                    beam.unlink(missing_ok=True)
                    run_analysis(run, f"POP {name} S{surf}")
                    _copy(beam, out / f"s{surf}.zbf")
                    summary["surfaces"].append({"surface": surf, "zbf": f"s{surf}.zbf",
                                                "header": list(run.GetResults().HeaderData.Lines)})
                if not name.endswith("_jones"):
                    for row in summary["surfaces"]:
                        row.update(_operands(zos, row["surface"]))
                _save(out / "truth.json", summary)
                print(f"[POP {name}] recorded", flush=True)
            finally:
                try:
                    run.Close()
                finally:
                    beam.unlink(missing_ok=True)


def record_controls(zos, names=("default", "aperture", "energy", "resample", "resample_phase", "resample_auto")):
    for name in names:
        base = {"default": "sequential", "aperture": "space", "energy": "focusing", "resample": "space",
                "resample_phase": "sequential", "resample_auto": "sequential"}[name]
        dest = DEST / "controls"
        dest.mkdir(exist_ok=True)
        with TemporaryDirectory() as folder:
            native = _lens(base, Path(folder))
            zos.load(native)
            if name == "aperture":
                row = zos.system.LDE.GetSurfaceAt(1)
                aperture = row.ApertureData
                spec = aperture.CreateApertureTypeSettings(zos.zosapi().Editors.LDE.SurfaceApertureTypes.CircularAperture)
                spec._S_CircularAperture.MaximumRadius = .43
                if not aperture.ChangeApertureTypeSettings(spec):
                    raise RuntimeError("OpticStudio refused the circular aperture")
            if name.startswith("resample"):
                pop = zos.system.LDE.GetSurfaceAt(1).PhysicalOpticsData
                pop.ResampleAfterRefraction, pop.AutoResample = True, name == "resample_auto"
                sampling = zos.zosapi().Editors.LDE.XYSampling
                pop.XSampling, pop.YSampling = sampling.S64, sampling.S32
                pop.XWidth, pop.YWidth = (3., 5.) if name == "resample" else (5., 3.)
                saved = Path(folder) / f"{name}.zmx"
                zos.system.SaveAs(str(saved))
                _copy(saved, dest / saved.name)
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
            out = Path(zos.app.POPDir) / f"rtc-{uuid4().hex}.zbf"
            try:
                cfg = run.GetSettings().__implementation__
                if name != "default":
                    _settings(zos, cfg, base)
                cfg.SaveOutputBeam = True
                cfg.OutputBeamFile = out.name
                if name == "energy":
                    cfg.EndSurface.SetSurfaceNumber(1)
                    if not cfg.SaveTo(str(native.with_suffix(".CFG"))):
                        raise RuntimeError("could not save POP settings")
                    rows = []
                    for t in sorted({1, 10, 20, 35, 40, 995, 999, *range(150, 901, 5)}):
                        value = zos.operand("POPD", 1, 2, [1, 51, t/1000])
                        rows.append([t/1000, value if math.isfinite(value) else None])
                    _save(dest / "energy.json", {"case": base, "surface": 1, "code": 51, "fraction_radius": rows})
                else:
                    data = {"case": base, "surfaces": [], "aperture_radius": .43 if name == "aperture" else None}
                    for surf in (range(1, 5) if name == "default" else (1,)):
                        cfg.EndSurface.SetSurfaceNumber(surf)
                        run_analysis(run, name)
                        fname = f"{name}-{surf}.zbf"
                        _copy(out, dest / fname)
                        data["surfaces"].append({"surface": surf, "zbf": fname, "header": list(run.GetResults().HeaderData.Lines)})
                    _save(dest / f"{name}.json", data)
                print(f"[POP {name}] recorded", flush=True)
            finally:
                try:
                    run.Close()
                finally:
                    out.unlink(missing_ok=True)
