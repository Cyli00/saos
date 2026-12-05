"""记录双反射光路的实/近轴交点、能量、入射角及鬼瞳数据。"""

import math

from case_variants import CASES
from record_operand_truth import DEST
from record_rays import _save


CASES_PAIRS = {"sequential": ((2, 1), (3, 1), (3, 2), (4, 2)),
               "iris": ((2, 1), (4, 3), (8, 7), (7, 4), (8, 2)),
               "reflective": ((4, 2), (4, 3), (2, 1)), "folded": ((6, 5), (5, 3))}
RAYS = ((0., 0., 0., 0.), (.2, -.3, .34, -.45), (-.36, .52, -.62, .28), (0., 1., 0., .85))


def record(zos):
    destination = DEST / "ghost"
    destination.mkdir(parents=True, exist_ok=True)
    for case, pairs in CASES_PAIRS.items():
        zos.load(CASES / f"{case}.zmx")
        last = zos.system.LDE.NumberOfSurfaces - 1
        rows = []

        def read(name, a, b, args):
            value = zos.operand(name, a, b, args)
            rows.append([name, a, b, list(args), value if math.isfinite(value) else None])

        for first, second in pairs:
            for ray in RAYS:
                for name in ("GPRX", "GPRY", "GPSX", "GPSY", "GPRT"):
                    read(name, first, second, ray)
                for selector in (0, second, second+1, last, -1, -first, -last):
                    for vig in (0, 1):
                        read("GAOI", first, second, (*ray, selector, vig))
        for first, second in (*pairs, (0, 0), (-1, -1), (-1, 1), (2, -1), (1, 2), (last, last-1)):
            for mode in (0, 1, 2):
                read("GPIM", first, second, (mode,))
        if case == "sequential":
            for first, second in pairs:
                read("GAOI", first, second, (0., 0., .34, -.45, -1, 1))
        _save(destination / f"{case}.json", {"case": case, "source": "OpticStudio 24.1 ZOS-API GetOperandValue", "rows": rows})
        print(f"[ghost operands {case}] {len(rows)} native values", flush=True)
    record_vignetting(zos)


def record_vignetting(zos):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from rtc import zmx
    from rtc.analysis.ghost import ghost_path
    from rtc.system import OpticalSystem
    from saos.backend.rtc_lens import write

    result = {}
    with TemporaryDirectory() as folder:
        for case, pairs in CASES_PAIRS.items():
            system = OpticalSystem(zmx.parse(CASES / f"{case}.zmx"))
            for first, second in pairs:
                path = ghost_path(system, first, None if system.items[second-1].reflect else second)
                native = Path(folder) / f"{case}-{first}-{second}.zmx"
                write(path.system.lens, native)
                zos.load(native)
                fields = zos.system.SystemData.Fields
                fields.SetVignetting()
                factors = [[float(getattr(fields.GetField(i), attr)) for attr in ("VDX", "VDY", "VCX", "VCY", "VAN")]
                           for i in range(1, fields.NumberOfFields+1)]
                result[native.stem] = {"field_factors": factors, "RAID1": [zos.operand("RAID", 1, 0, r) for r in RAYS]}
    _save(DEST / "ghost" / "vignetting.json", result)
