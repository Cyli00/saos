"""单模耦合操作数的边界输入及非序列平板与顺序等效镜头的公开接口对照。"""

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from case_variants import CASES
from record_fiber import DEST, _lens
from record_rays import _save
from rtc import zmx
from rtc.analysis.fiber_plate import fiber_system
from saos.backend import rtc_lens


def _edge_inputs():
    default = [1, 2, 1, 0, .02, .02, 0, 0]
    yield default
    for col, values in ((0, [-1, 0, 2]), (1, [-1, 0, 1, 3, 99]), (2, [-1, 0, 2, 99, 1.7]),
                        (3, [-1, 1, 2]), (4, [-.02, 0., 1e-8, .0001, .001, .1]),
                        (5, [-.02, 0., 1e-8, .001, .1]), (6, [-1, 1, 2, 3, 4, 5, 6, 1.49, 1.5, 1.7]),
                        (7, [-1, 1, 2])):
        for value in values:
            args = default.copy()
            args[col] = value
            yield args
    for ignore in (0, 1):
        for source in (0., .0001, .02):
            for data in (2, 4):
                yield [1, 2, 1, ignore, source, .02, data, 0]


def _compare(zos, path):
    zos.load(path)
    lens = zmx.parse(path)
    end, wave = lens.surfaces[-1].index, lens.primary_wave
    values = {}
    for field in (1, 2):
        for sample in (1, 2):
            values[f"field{field}_samp{sample}"] = [zos.operand("FICL", sample, wave, [field, 1, .1, .1, col, 0])
                                                    for col in range(6)]
    quantities = ("REAX", "REAY", "RAID", "OPDX", "PLEN", "OPTH")
    rays = []
    for hy in (0., 1.):
        for px, py in ((0., 0.), (0., .1), (.4, -.25), (0., .8), (1., 0.)):
            args = [0., hy, px, py]
            vals = [zos.operand(name, 0 if name == "OPDX" else 1 if name == "PLEN" else end,
                                end if name == "PLEN" else wave, args) for name in quantities]
            rays.append([args, vals])
    h = zos.huygens(wave=wave, pupil=32, image=32)
    try:
        psfs = []
        for field in (1, 2):
            result = h.psf(field, 1.)
            if result is None:
                raise RuntimeError("no Huygens PSF for mixed plate comparison")
            grid, dx, dy = result
            psfs.append({"field": field, "spacing_um": [dx, dy], "grid": np.asarray(grid).tolist()})
    finally:
        h.close()
    return {"FICL": values, "ray_columns": quantities, "rays": rays, "huygens": psfs}


def record(zos):
    DEST.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        zos.load(_lens(folder, "sequential_finite"))
        edges = [[args, zos.operand("FICL", *args[:2], args[2:])] for args in _edge_inputs()]
        _save(DEST / "operand_inputs.json", {"source": "OpticStudio 24.1.0 ZOS-API", "case": "sequential_finite",
                                             "FICL": edges})
        rows = []
        for before, image in (("", ""), ("", "N-BK7"), ("N-SF5", ""), ("N-SF5", "N-SF5"), ("N-SF5", "N-BK7")):
            zos.system.LDE.GetSurfaceAt(3).Material = before
            zos.system.LDE.GetSurfaceAt(4).Material = image
            values = [zos.operand("FICL", 1, 2, [1, 1, .1, .15, col, 0]) for col in (0, 1, 2, 4)]
            rows.append([before, image, values])
        _save(DEST / "immersion.json", {"source": "OpticStudio 24.1.0 ZOS-API", "case": "sequential_finite",
                                        "data_columns": [0, 1, 2, 4], "rows": rows})
        mixed = folder / "mixed.zmx"
        shutil.copyfile(CASES / mixed.name, mixed)
        seq = folder / "mixed_sequential.zmx"
        rtc_lens.write(fiber_system(mixed).lens, seq)
        _save(DEST / "mixed_plate.json", {"source": "OpticStudio 24.1.0 ZOS-API", "case": "mixed",
                                          "equivalent_zmx": zmx.decode_zmx_bytes(seq.read_bytes()),
                                          "mixed": _compare(zos, mixed), "sequential": _compare(zos, seq)})
