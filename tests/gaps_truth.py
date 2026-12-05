"""记录待对账边界在 OpticStudio 上的逐项数值。"""

import json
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
