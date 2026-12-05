"""在标准处方上用公开 MFE API 逐项录制光线、光程与法向量操作数。"""

import math
import time

from case_variants import CASES
from record_operand_truth import DEST
from record_ray_power import _columns
from record_rays import _save
from rtc import zmx

RAYS = ("RAEN", "RAIN", "RENA", "RENB", "RENC", "RETX", "RETY", "HHCN", "OPTH")
FANS = ("DXDX", "DXDY", "DYDX", "DYDY")
RANGES = ("PLEN", "MNRE", "MNRI", "MXRE", "MXRI")
NORMALS = ("NORX", "NORY", "NORZ", "NORD")
LIMITS = ("MXAI", "MNAI")


def _samples(lens):
    end = lens.surfaces[-1].index
    for s, w, ray in ((1, 1, [.2, -.4, -.35, .45]), (2, 2, [.3, .6, .4, -.55]),
                      (min(3, end), 3, [0., 0., .41, -.22]), (end, 0, [0., .55, -.2, .65]),
                      (0, 0, [.1, .2, .34, .15]), (1, 0, [0., 0., 0., 0.])):
        for op in RAYS:
            yield op, s, w, ray
        for op in FANS:
            yield op, s, w, ray
    for first, last, w in ((1, 2, 1), (2, end, 0), (1, end, 3), (2, 2, 2)):
        ray = [.2, -.4, -.35, .45]
        yield "PLEN", first, last, ray
        for op in RANGES[1:]:
            yield op, first, last, [*ray, w]
    for s in (1, 2, min(3, end)):
        for g in (0, 1):
            for op in NORMALS:
                yield op, s, 0, [.31, -.52, g]
    for s, w, fld, symmetry in ((1, 1, 1, 0), (2, 2, 2, 1), (0, 0, 0, 0), (1, 1, 2, 2)):
        for selector in range(5):
            for op in LIMITS:
                yield op, s, w, [fld, symmetry, selector]
    for w in (0, 1, 2, 3):
        yield "WLEN", w, 0, []
        yield "WLEN", 0, w, []
    edge = [.2, .35, -.31, .25]
    for i, j in ((0, 0), (1, 0), (2, 0), (0, 2), (3, 3), (3, 1), (3, 2)):
        yield "PLEN", i, j, edge
    for op in RAYS:
        yield op, 2, 0, edge
        yield op, end, 2, [.2, .1, 12., 8.]
    for op in FANS:
        yield op, 0, 2, [.2, .1, 12., 8.]


def record(zos):
    folder = DEST / "rays"
    folder.mkdir(exist_ok=True, parents=True)
    for case in ("sequential", "reflective", "iris", "folded"):
        path = CASES / f"{case}.zmx"
        zos.load(path)
        lens = zmx.parse(path)
        samples = list(_samples(lens))
        columns = {op: _columns(zos, op) for op in sorted({row[0] for row in samples})}
        rows = []
        deadline = time.monotonic() + 180
        for op, i, j, data in samples:
            if time.monotonic() > deadline:
                raise TimeoutError(f"ray operand recording exceeded 180 s for {case}")
            value = zos.operand(op, i, j, data)
            rows.append([op, i, j, data, value if math.isfinite(value) else None])
        specs = [{"type": op, "params": [1, end, .2, -.4, -.35, .45, 1], "target": target, "weight": 1.}
                 for op in RANGES[1:] for target in (0., 2., 8., 60.) for end in (2, lens.surfaces[-1].index)]
        zos.merit_clear()
        zos.merit_add(specs)
        bounds = [dict(spec, value=row["value"]) for spec, row in zip(specs, zos.merit_rows(), strict=True)]
        _save(folder / f"{case}.json", {"source": "OpticStudio 24.1 public ZOS-API MFE", "case": case,
                                        "columns": columns, "rows": rows, "bounds": bounds})
        print(f"[ray operands {case}] {len(rows)} measurements", flush=True)
