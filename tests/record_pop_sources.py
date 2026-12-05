"""在同一空气平面记录各类输入束、自动采样及文件输入的公开分析结果。"""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from record_beams import run_analysis
from record_pop import DEST, _copy, _lens
from record_rays import _save
from rtc.pop.zbf import read_beam, write_zbf

SOURCES = {
    "waist": ("GaussianWaist", (.5, .32, .13, -.07)),
    "waist_peak": ("GaussianWaist", (.5, .32, .13, -.07)),
    "hermite": ("GaussianWaist", (.5, .32, .13, -.07, 0., 0., 2., 1.)),
    "truncated": ("GaussianWaist", (.5, .32, .13, -.07, .45, .36)),
    "angle": ("GaussianAngle", (.021, .032, .13, -.07)),
    "size_angle": ("GaussianSizeAngle", (.64, .43, .021, -.035, .13, -.07)),
    "astigmatic": ("AstigmaticGaussian", (.5, .32, 1400., -75., .13, -.07)),
    "tophat": ("TopHat", (.7, .42, .13, -.07)),
    "laguerre": ("DLL", (1., 2., .45, .3)),
    "coherent": ("Multimode", (1., 1.)),
    "incoherent": ("Multimode", (1., 1.)),
    "file_control": ("File", ()),
    "file": ("File", ()),
    "file_text": ("File", ()),
    "sequential_w03": ("GaussianWaist", (.3, .3)),
    "sequential_64": ("GaussianWaist", (.5, .5)),
    "waist_joint": ("GaussianWaist", (.5, .32, .13, -.07)),
    "astigmatic_joint": ("AstigmaticGaussian", (.5, .32, 1400., -75., .13, -.07)),
    "polarized": ("GaussianWaist", (.5, .32, .13, -.07)),
    "truncated_64": ("GaussianWaist", (.5, .32, .13, -.07, .45, .36)),
    "truncated_other": ("GaussianWaist", (.5, .32, .13, -.07, .30, .6)),
    "truncated_swap": ("GaussianWaist", (.5, .32, .13, -.07, .7, .15)),
    "astigmatic_joint_swap": ("AstigmaticGaussian", (.32, .5, -75., 1400., -.07, .13)),
    "sequential_128": ("GaussianWaist", (.5, .5)),
    "sequential_256": ("GaussianWaist", (.5, .5)),
    "sequential_xy": ("GaussianWaist", (.5, .3)),
    "sequential_xy_64": ("GaussianWaist", (.5, .3)),
    "sequential_xy_swap": ("GaussianWaist", (.3, .5)),
    "sequential_xy_mild": ("GaussianWaist", (.5, .4)),
    "sequential_power1": ("GaussianWaist", (1., 1.)),
    "sequential_power2": ("GaussianWaist", (2., 2.)),
    "sequential_power5": ("GaussianWaist", (5., 5.)),
}


def record_sources(zos, names=()):
    import System

    destination = DEST / "sources"
    destination.mkdir(parents=True, exist_ok=True)
    for name in names or SOURCES:
        kind, parameters = SOURCES[name]
        with TemporaryDirectory() as directory:
            root = Path(directory)
            sequential = name.startswith("sequential_")
            zos.load(_lens("sequential" if sequential else "space", root))
            popdir = Path(zos.app.POPDir)
            beamfile = popdir / f"rtc-{uuid4().hex}.zbf"
            inputfile = popdir / f"rtc-{uuid4().hex}.zbf"
            zmm = popdir / f"rtc-{uuid4().hex}.zmm"
            run = zos.system.Analyses.New_Analysis(zos.zosapi().Analysis.AnalysisIDM.PhysicalOpticsPropagation)
            try:
                cfg = run.GetSettings().__implementation__
                if name == "polarized":
                    _save(destination / "defaults.json", {
                        "source": "OpticStudio 24.1.0 public ZOS-API, fresh POP analysis without lens CFG",
                        "sampling": [str(cfg.XSampling), str(cfg.YSampling)],
                        "start_end": [cfg.StartSurface.GetSurfaceNumber(), cfg.EndSurface.GetSurfaceNumber()],
                        "field_wave": [cfg.Field.GetFieldNumber(), cfg.Wavelength.GetWavelengthNumber()],
                        "widths": [cfg.XWidth, cfg.YWidth], "beam_type": str(cfg.BeamType),
                        "beam_parameters": [cfg.GetParameterValue(i) for i in range(cfg.NumberOfParameters)],
                        "fiber_type": str(cfg.FiberType), "fiber_waists": [cfg.GetFiberParameterValue(i) for i in range(2)],
                        "compute_fiber": bool(cfg.ComputeFiberCouplingIntegral), "use_total_power": bool(cfg.UseTotalPower),
                        "peak_irradiance": cfg.PeakIrradiance, "total_power": cfg.TotalPower})
                cfg.StartSurface.SetSurfaceNumber(1)
                cfg.EndSurface.SetSurfaceNumber(1)
                cfg.Wavelength.SetWavelengthNumber(2)
                cfg.Field.SetFieldNumber(1)
                sampling = int(name.rsplit("_", 1)[1]) if name.rsplit("_", 1)[-1].isdigit() else 32
                cfg.XSampling = System.Enum.Parse(cfg.XSampling.GetType(), f"S_{sampling}x{sampling}")
                cfg.YSampling = cfg.XSampling
                cfg.UsePolarization = kind == "File" or name == "polarized"
                cfg.SeparateXY = (not sequential or name.startswith("sequential_xy")) and "_joint" not in name
                if name == "polarized" or kind == "File":
                    pol = zos.system.SystemData.Polarization
                    pol.Unpolarized = False
                    pol.Jx, pol.Jy, pol.XPhase, pol.YPhase = .8, .6, 0., 37.
                cfg.BeamType = System.Enum.Parse(cfg.BeamType.GetType(), kind)
                data = {"source": "OpticStudio 24.1.0 public ZOS-API", "type": kind, "parameters": parameters,
                        "x_width": 4., "y_width": 4. if sequential else 3., "wave_um": .5876,
                        "surface": 1, "prescription": "sequential" if sequential else "space",
                        "sampling": sampling, "separate_xy": bool(cfg.SeparateXY),
                        "use_polarization": bool(cfg.UsePolarization), "input_power": 1., "peak_irradiance": None}
                if name == "polarized" or kind == "File":
                    data["jones_xy_phase_deg"] = [.8, .6, 0., 37.]
                if name == "truncated_other":
                    data.update(x_width=5., y_width=2.)
                if name.startswith("sequential_power"):
                    data.update(x_width=parameters[0]*10, y_width=parameters[1]*10)
                if kind == "Multimode":
                    lines = [name.upper(), "GW 0.6 .5 .3 .1 -.2 0 0 1 0", "GW 0.4 .3 .45 -.2 .1 0 0 0 2"]
                    zmm.write_text("\n".join(lines) + "\n", encoding="ascii")
                    cfg.BeamTypeFilename = zmm.name
                    data["zmm"] = lines
                elif kind == "DLL":
                    cfg.BeamTypeFilename = "Laguerre beam.dll"
                    data["dll"] = cfg.BeamTypeFilename
                elif kind == "File":
                    original = DEST / "polarized" / "s4.zbf"
                    beam, efficiencies = read_beam(original, input_power=1., surface=4)
                    if name == "file_control":
                        _copy(original, inputfile)
                    elif name == "file_text":
                        write_zbf(inputfile, beam, receiver_efficiency=efficiencies[0], system_efficiency=efficiencies[1], text=True)
                    else:
                        write_zbf(inputfile, beam, receiver_efficiency=efficiencies[0], system_efficiency=efficiencies[1])
                    cfg.BeamTypeFilename = inputfile.name
                    cfg.ReadPowerFromFile()
                    data["input_power"] = cfg.TotalPower if cfg.UseTotalPower else None
                    data["peak_irradiance"] = cfg.PeakIrradiance if cfg.UsePeakIrradiance else None
                    data["input"] = "polarized/s4.zbf"
                for i, value in enumerate(parameters):
                    cfg.SetParameterValue(i, value)
                if name == "waist_peak":
                    cfg.UsePeakIrradiance, cfg.PeakIrradiance = True, 2.5
                    data.update(input_power=None, peak_irradiance=2.5)
                elif kind != "File":
                    cfg.UseTotalPower, cfg.TotalPower = True, 1.
                if kind != "File":
                    cfg.AutoCalculateBeamSampling()
                    data["auto_widths"] = [cfg.XWidth, cfg.YWidth]
                    cfg.XWidth, cfg.YWidth = data["x_width"], data["y_width"]
                cfg.OutputBeamFile = beamfile.name
                cfg.SaveOutputBeam, cfg.SaveBeamAtAllSurfaces = True, False
                cfg.ZeroPhaseLevel = 0.
                run_analysis(run, f"POP input {name}")
                data["header"] = list(run.GetResults().HeaderData.Lines)
                if not beamfile.is_file():
                    raise RuntimeError(f"POP input {name} returned no ZBF: {data['header']}")
                _copy(beamfile, destination / f"{name}.zbf")
                _save(destination / f"{name}.json", data)
                if name == "sequential_xy":
                    from record_pop_fiber import _grid

                    cfg.SaveOutputBeam = False
                    measurements = {}
                    for kind in ("Phase", "TransferPhase", "TransferMagnitude"):
                        values, axes, header = _grid(run, cfg, kind)
                        measurements[kind] = {"values": values, "axes": axes, "header": header}
                    _save(destination / "sequential_xy_transfer.json", measurements)
                print(f"[POP input {name}] recorded", flush=True)
            finally:
                try:
                    run.Close()
                finally:
                    for file in (beamfile, inputfile, zmm):
                        file.unlink(missing_ok=True)
