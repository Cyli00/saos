"""记录待对账边界在 OpticStudio 上的逐项数值。"""

import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile

import case_variants

DIRECTORY = Path(__file__).parent / "fixtures" / "rtc" / "gaps"


def save(name, data):
    DIRECTORY.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=DIRECTORY, delete=False) as stream:
        stage = Path(stream.name)
    try:
        stage.write_bytes(data)
        stage.replace(DIRECTORY / name)
    finally:
        stage.unlink(missing_ok=True)


def illumination_cells(zos):
    from tempfile import TemporaryDirectory

    raw = json.loads((DIRECTORY.parent / "rays" / "iris_no_apertures.json").read_bytes())["zmx"]
    records = []
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "iris.zmx"
        path.write_text(raw, encoding="utf-16")
        zos.load(path)
        surface = zos.system.LDE.GetSurfaceAt(1)
        for field, x, y in ((1, -.68, -1.02), (3, 0., -3.72)):
            values = []
            for dx, dy in ((20., 20.), (x, y)):
                aperture = dict(type="rectangular_obscuration", x_half=.06, y_half=.06,
                                x_decenter=dx, y_decenter=dy)
                zos._set_surface_aperture(zos.zosapi(), surface, aperture, "RI single integration cell")
                values.append(zos.operand("EFNO", 10, 2, [field, 0.]))
            records.append([field, x, y, *values])
    save("illumination-cells.json", (json.dumps(records, separators=(",", ":")) + "\n").encode())


def ray_angles(zos):
    rows = {}
    for name in ("sequential", "iris", "folded", "reflective"):
        zos.load((case_variants.CASES / f"{name}.zmx").resolve())
        rows[name] = []
        for surface in range(1, zos.surface_count()):
            for wave in (1, 2):
                for pupil in ([0., 0., 0., 0.], [0., .6, -.2, .55], [.3, -.6, .4, -.32]):
                    rows[name].append([surface, wave, pupil, zos.operand("RAED", surface, wave, pupil)])
    save("ray-angles.json", json.dumps(rows, separators=(",", ":")).encode())


GROUPS = {"angles": ray_angles, "illumination": illumination_cells}


def posed_pupils(zos):
    import gzip
    from tempfile import TemporaryDirectory

    records = {}
    for name in ("folded", "sequential_reverse", "sequential_explicit"):
        source = (DIRECTORY.parent / "geometry" / f"{name}.json" if name == "sequential_explicit"
                  else DIRECTORY.parent / "wave" / f"{name}-posed.json")
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            native = Path(folder) / "lens.zmx"
            native.write_text(json.loads(source.read_bytes())["zmx"], encoding="utf-16")
            zos.load(native)
            wave = next(i for i, w in enumerate(zos.system_info()["wavelengths"], 1) if w["primary"])
            rays = zos.trace_batch([(wave, 0., 0., 0., py) for py in (0., .001)], zos.surface_count()-1)
            data = {op: zos.operand(op, 0, 0, []) for op in ("EXPP", "EXPD")}
            data["rays"] = [[getattr(rays, k)[i] for k in "xyzlmn"] for i in (0, 1)]
            options = dict(Field=1, Wavelength=wave, PupilSampleSize="S_64x64", ImageSampleSize="S_32x32", ImageDelta=1.)
            data["huygens"] = zos.analysis("HuygensPsf", options, native.with_suffix(".txt"))["grids"][0]["values"]
            data["settings"] = options
            records[name] = data
    save("posed-pupils.json.gz", gzip.compress(json.dumps(records, separators=(",", ":")).encode(), mtime=0))


GROUPS["posed"] = posed_pupils


SHAPES = {
    "spider": {"type": "spider", "arms": 3, "width": .5},
    "ellipse": {"type": "elliptical", "x_half": 3.125, "y_half": 2.5},
    "ellipse_obscuration": {"type": "elliptical_obscuration", "x_half": 1.25, "y_half": .625},
    "rect_obscuration": {"type": "rectangular_obscuration", "x_half": 1.25, "y_half": .625},
}
ANALYSES = {
    "FftPsf": {"SampleSize": "PsfS_32x32", "OutputSize": "PsfS_64x64"},
    "FftMtf": {"SampleSize": "S_32x32"},
    "HuygensPsf": {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32", "ImageDelta": 1.},
    "HuygensMtf": {"PupilSampleSize": "S_32x32", "ImageSampleSize": "S_32x32"},
}


def _samples(aperture):
    dx, dy = (aperture.get(k, 0.) for k in ("x_decenter", "y_decenter"))
    points = set(case_variants.pupil_grid(11))
    if aperture["type"] == "spider":
        width = aperture["width"]/2
        for arm in range(aperture["arms"]):
            th = -arm*2*math.pi/aperture["arms"]
            c, s = math.cos(th), math.sin(th)
            for t in (0., 1.25, -1.25):
                for edge in (-width, width):
                    for d in (-1e-8, -1e-12, 0., 1e-12, 1e-8):
                        points.add(((dx+t*c-(edge+d)*s)/5, (dy+t*s+(edge+d)*c)/5))
    else:
        a, b = aperture["x_half"], aperture["y_half"]
        for u, v in ((1., 0.), (0., 1.), (-1., 0.), (0., -1.), (.6, .8), (1., 1.)):
            for d in (-1e-8, -1e-12, 0., 1e-12, 1e-8):
                points.add(((dx+a*u*(1+d))/5, (dy+b*v*(1+d))/5))
    return [(2, 0., 0., x, y) for x, y in sorted(points)]


def apertures(zos):
    import gzip
    from tempfile import TemporaryDirectory

    from rtc import zmx
    from saos import prescription

    DIRECTORY.mkdir(exist_ok=True)
    jobs = [(name, "sequential", offset, 0) for name in SHAPES for offset in (False, True)]
    jobs += [("spider", "reflective", True, 1)]
    for shape, case, offset, index in jobs:
        raw = case_variants.base(case)
        aperture = SHAPES[shape].copy()
        if offset:
            aperture.update(x_decenter=.3125, y_decenter=-.15625)
        raw["surfaces"][index]["aperture"] = aperture
        name = f"{case}-{shape}" + ("-decentred" if offset else "")
        zos.build(prescription.normalize(raw))
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            native = Path(folder) / "lens.zmx"
            zos.export_native(native)
            rays = _samples(aperture)
            traced = zos.trace_batch(rays, zos.surface_count()-1)
            analyses = []
            for analysis, settings in ANALYSES.items():
                options = {"Field": 1, "Wavelength": 2, **settings}
                result = zos.analysis(analysis, options, native.with_suffix(".txt"))
                analyses.append([analysis, options, result["grids"], result["series"]])
            doc = dict(source=f"OpticStudio {zos.identity()['version']} ZOS-API", case=case, aperture=aperture,
                       index=index+1, zmx=zmx.decode_zmx_bytes(native.read_bytes()), rays=rays,
                       error=traced.error.tolist(), vignette=traced.vignette.tolist(), analyses=analyses)
        save(f"{name}.json.gz", gzip.compress(json.dumps(doc, allow_nan=False, separators=(",", ":")).encode(), mtime=0))
        print(name, flush=True)


GROUPS["apertures"] = apertures


def distortion_field_zero(zos):
    from saos import prescription

    rows = []
    for norm in ("radial", "rectangular"):
        for x, y in ((.4, 1.2), (2., .5), (-1., .75)):
            raw = case_variants.base("sequential")
            raw["fields"] = dict(type="angle", normalization=norm, x=[0., x/2, x], y=[0., y/2, y])
            zos.build(prescription.normalize(raw))
            rows.append(dict(normalization=int(norm == "rectangular"), field=[x, y],
                             expected=[zos.operand("DIMX", 0, 2, [absolute]) for absolute in (0, 1)]))
    save("dimx.json", (json.dumps(rows, indent=2)+"\n").encode())


GROUPS["distortion"] = distortion_field_zero


def diffraction_energy(zos):
    zos.load((case_variants.CASES / "sequential.zmx").resolve())
    rows = []
    for pupil, image, delta in ((1, 1, 1.), (2, 1, 1.), (1, 2, 1.), (1, 0, 0.)):
        for shape in (1, 2, 3, 4):
            for op, target in (("DENF", .5), ("DENF", 2.), ("DENC", .15), ("DENC", .5)):
                data = [1, target, shape, 3, image, delta]
                rows.append([op, pupil, 1, data, zos.operand(op, pupil, 1, data)])
    save("energy-nodes.json", (json.dumps(rows, separators=(",", ":"))+"\n").encode())


GROUPS["energy"] = diffraction_energy


def spider_arms(zos):
    import gzip
    from saos import prescription

    records = []
    for count in (1, 2, 3, 4, 5, 6, 8):
        raw = case_variants.base("sequential")
        aperture = dict(SHAPES["spider"], arms=count, x_decenter=.3125, y_decenter=-.15625)
        raw["surfaces"][0]["aperture"] = aperture
        zos.build(prescription.normalize(raw))
        hits = zos.trace_batch(_samples(aperture), 1)
        records.append([count, [[x, y, int(v)] for x, y, v in zip(hits.x, hits.y, hits.vignette, strict=True)]])
    save("spider-arms.json.gz", gzip.compress(json.dumps(records).encode(), mtime=0))


GROUPS["spider-arms"] = spider_arms


def geometric_energy_radii(zos):
    from tempfile import TemporaryDirectory

    records = {}
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for name in ("sequential", "sequential_weights", "iris_vignetting", "reflective"):
            raw = json.loads((DIRECTORY.parent / "rays" / f"{name}.json").read_bytes())
            path = case_variants.CASES / f"{name}.zmx"
            if "zmx" in raw:
                path = Path(folder) / f"{name}.zmx"
                path.write_text(raw["zmx"], encoding="utf-16")
            zos.load(path.resolve())
            last = len(zos.system_info()["fields"]["items"])
            rows = []
            for sample in (32, 128, 256):
                for wave in ((0, 1) if name == "sequential_weights" else (1,)):
                    for field in ((1, last) if name == "sequential_weights" else (last,)):
                        options = {"Field": field, "Wavelength": wave, "ShowDiffractionLimit": True,
                                   "SampleSize": f"S_{sample}x{sample}"}
                        chart = zos.analysis("GeometricEncircledEnergy", options, Path(folder) / "energy.txt")
                        series, = chart["series"]
                        fractions = series["y"]["Fraction"]
                        rows.append([sample, wave, field, series["x"][1] * 396, fractions[:8] + fractions[8::8]])
            records[name] = rows
    save("geometric-energy-radii.json", (json.dumps(records, separators=(",", ":")) + "\n").encode())


GROUPS["geometric-energy-radii"] = geometric_energy_radii


def strehl(zos):
    from tempfile import TemporaryDirectory

    records = {}
    variants = (("folded", (1, 2)), ("iris_real", (1, 2, 3)), ("sequential_reverse", (1, 2)),
                ("gaussian", (1, 2)), ("sequential", (4,)))
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for name, levels in variants:
            path = case_variants.CASES / f"{name}.zmx"
            if not path.exists():
                sub = {"iris_real": "wave", "gaussian": "modes", "sequential_reverse": "geometry"}[name]
                raw = json.loads((DIRECTORY.parent / sub / f"{name}.json").read_bytes())["zmx"]
                path = Path(folder) / f"{name}.zmx"
                path.write_text(raw, encoding="utf-16")
            zos.load(path.resolve())
            field = len(zos.system_info()["fields"]["items"])
            records[name] = [[n, w, field, zos.operand("STRH", n, w, [field, 0, 0, 0, 0, 0])]
                             for n in levels for w in ((2,) if n == 4 else (0, 2))]
    save("strehl.json", (json.dumps(records, separators=(",", ":")) + "\n").encode())


GROUPS["strehl"] = strehl


def operand_rays(zos):
    import gzip
    from tempfile import TemporaryDirectory

    name = "operand-rays.json.gz"
    records = json.loads(gzip.decompress((DIRECTORY / name).read_bytes()))
    with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "case.zmx"
        for record in records:
            path.write_text(record["zmx"], encoding="utf-16")
            zos.load(path)
            for row in record["rows"]:
                op, surf, wave, params, _ = row
                row[-1] = zos.operand(op, surf, wave, params)
            if "mirror" in record:
                samples, _, analyses = record["mirror"]
                traced = zos.trace_batch(samples, zos.surface_count() - 1)
                record["mirror"][1] = [getattr(traced, k).tolist() for k in ("x", "y", "z", "l", "m", "n", "error", "vignette")]
                for row in analyses:
                    analysis, settings, _ = row
                    row[-1] = zos.analysis(analysis, settings, path.with_suffix(".txt"))["grids"]
    save(name, gzip.compress(json.dumps(records, allow_nan=False, separators=(",", ":")).encode(), mtime=0))


GROUPS["operand-rays"] = operand_rays
