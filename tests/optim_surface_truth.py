"""录制曲面统计操作数的参数、原生曲面及 MFE 行。"""

import tempfile
from datetime import date
from pathlib import Path

from optim_constraint_truth import ROOT, _headers, _prescription, _save
from rtc.textio import decode_text

SHAPE = ("DSAG", "DSLP", "DCRV")
PHASE = ("DPHS", "QSLP")


def _surface_prescription(case):
    p = _prescription("asphere" if case == "asphere" else "sequential")
    if case == "biconic":
        p["surfaces"][0].update(type="Biconic", params={"par1": -90.0, "par2": -0.3})
    if case == "binary":
        p["surfaces"][0].update(type="Binary2", params={"par13": 2, "par14": 5.0, "par15": -80.0, "par16": 6.0})
    return p


def record(zos):
    result = {"source": "OpticStudio 24.1 ZOS-API MFE", "date": date.today().isoformat(), "cases": {}}
    with tempfile.TemporaryDirectory() as directory:
        for case in ("sequential", "asphere", "biconic", "binary"):
            zos.build(_surface_prescription(case))
            names = (*SHAPE, *PHASE, "OMMI", "OMMX", "OMSD")
            headers = _headers(zos, names)
            result["columns"] = headers
            result["absent"] = sorted(set(names) - headers.keys())
            zos.merit_clear()
            path = Path(directory) / f"{case}.zmx"
            zos.export_native(path)
            rows = []
            for op in (PHASE if case == "binary" else SHAPE):
                for orientation in range(4 if "Orientation" in headers[op] else 1):
                    for sample, remove, bfs in ((1, 0, 0), (2, 0, 0), (1, 1, 0), (1, 2, 0), (1, 2, 1), (1, 2, 2), (1, 3, 0)):
                        if bfs and op in PHASE:
                            continue
                        for data in range(1, 13 if op in PHASE else 17):
                            args = [1, 0, data, sample, 0, remove, bfs, orientation]
                            rows.append({"type": op, "params": args})
            zos.merit_append(rows)
            observed = zos.merit_rows()
            result["cases"][case] = {"zmx": decode_text(path.read_bytes()),
                                     "rows": [[s["type"], s["params"], v["value"]] for s, v in zip(rows, observed, strict=True)]}
    _save(ROOT / "rtc/optim/surface_data.json", result)
    record_defaults(zos)


def record_defaults(zos):
    result = {}
    for name, ops in (("sequential", SHAPE), ("binary", PHASE)):
        zos.build(_surface_prescription(name))
        result[name] = [[op, data, sample, zos.operand(op, 1, 0, [data, sample])]
                        for op in ops for data in (0, 1) for sample in (0, 1)]
    _save(ROOT / "rtc/optim/surface_defaults.json", result)
