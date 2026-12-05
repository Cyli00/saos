"""用公开 MFE 文件与编辑器接口记录有行依赖的数学、跳转和边界操作数。"""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from saos.backend.zos import _mf_line, _read_mf, _write_mf

FIXTURES = Path(__file__).parent / "fixtures"
DEST = FIXTURES / "rtc" / "operands" / "math"


def _row(op, *params, target=0., weight=1.):
    return dict(type=op, params=list(params), target=target, weight=weight)


def _groups():
    inputs = [_row("CONS", target=x, weight=0.) for x in (-.25, .5, 0., 4., -3., 90., 1.)]
    inputs.append(_row("CVVA", 1, weight=0.))
    rows = inputs.copy()
    for op in ("ACOS", "ASIN", "ATAN", "COSI", "SINE", "TANG"):
        for num, flag in ((1, 0), (2, 1), (4, 0), (5, 1), (6, 1), (7, 0), (8, 0), (8, 1)):
            rows.append(_row(op, num, flag))
    for op in ("ABSO", "SQRT", "RECI", "LOGE", "LOGT", "OPVA"):
        rows.extend(_row(op, num) for num in (1, 2, 3, 4, 5, 8))
    for op in ("ABGT", "ABLT", "OPGT", "OPLT"):
        rows.extend(_row(op, num, target=t) for num, t in ((1, .125), (1, .5), (2, -.25), (8, .25), (8, 0.)))
    for op in ("DIFF", "SUMM", "PROD", "DIVI"):
        rows.extend(_row(op, aa, bb) for aa, bb in ((1, 2), (2, 1), (8, 2), (1, 3)))
    for op in ("PROB", "DIVB"):
        rows.extend(_row(op, num, 0, f) for num, f in ((8, 2.5), (2, -1.5), (4, 0.)))
    for op in ("MAXX", "MINN", "OSUM", "QSUM", "EQUA"):
        rows.extend(_row(op, a, b, target=t) for a, b, t in ((1, 5, 0.), (5, 1, 0.), (8, 8, .25),
                                                               (1, 3, .25), (1, 5, 2.), (7, 8, .1)))
    for spec in rows:
        if spec["type"] in {"ACOS", "ASIN", "TANG", "SQRT", "RECI", "DIVI", "DIVB"} and 8 not in spec["params"]:
            spec["weight"] = 0.
    yield "math", rows
    yield "finite", [r for r in rows if not (
        r["type"] == "ASIN" and r["params"][0] in (4, 5, 6)
        or r["type"] in {"TANG", "DIVI", "RECI"} and 6 in r["params"]
        or r["type"] == "RECI" and r["params"] == [3]
        or r["type"] == "DIVI" and r["params"] == [1, 3])]
    yield "division", [_row("CONS", target=i, weight=0.) for i in (-2., 0., 3., 1e-22, 1e-14)] + [
        _row(op, *args) for op, args in (("DIVI", (3, 2)), ("DIVI", (2, 2)), ("DIVI", (1, 4)),
                                        ("DIVI", (3, 5)), ("RECI", (4,)), ("RECI", (5,)),
                                        ("DIVB", (3, 0, 1e-22)), ("DIVB", (1, 0, 1e-14)))]
    for name in ("GOTO", "ENDX", "SKIN", "SKIS"):
        yield name, [_row("CONS", target=2., weight=0.), _row(name, 5) if name != "ENDX" else _row(name),
                     _row("CONS", target=3., weight=0.), _row("OPVA", 1, target=1., weight=9.),
                     _row("OPVA", 3, target=1., weight=1.), _row("OPVA", 1, target=0., weight=2.)]

    yield "small", [_row("CONS", target=i, weight=0.) for i in (-1e-22, -1e-20, 1e-20, -1e-19)] + [
        _row("RECI", j) for j in (1, 2, 3, 4)]
    for target in (3, 9):
        yield f"goto_{target}", [_row("CONS", target=2., weight=0.), _row("GOTO", target), _row("OPVA", 1, target=1.)]
    yield "usym", [_row("USYM"), _row("CONS", target=3., weight=0.), _row("SKIS", 5),
                   _row("OPVA", 2, target=1.), _row("OPVA", 2)]


def _finite(value):
    return value if math.isfinite(value) else str(value)


def record(zos):
    DEST.mkdir(parents=True, exist_ok=True)
    columns = [getattr(zos.zosapi().Editors.MFE.MeritColumn, f"Param{i}") for i in range(1, 9)]
    for case in ("sequential", "folded"):
        zos.load(FIXTURES / "cases" / f"{case}.zmx")
        mfe = zos.system.MFE
        output = {"source": "OpticStudio 24.1 MFE.CalculateMeritFunction", "case": case, "groups": {}}
        with TemporaryDirectory(dir=DEST) as tmp:
            original = Path(tmp) / "orig.MF"
            mfe.SaveMeritFunction(str(original))
            header, _ = _read_mf(original)
            try:
                for name, rows in _groups():
                    native = Path(tmp) / "rows.MF"
                    _write_mf(native, header, [_mf_line(spec, i) for i, spec in enumerate(rows, 1)])
                    mfe.LoadMeritFunction(str(native))
                    value = float(mfe.CalculateMeritFunction())
                    if mfe.NumberOfOperands != len(rows):
                        raise RuntimeError(f"{name}: native editor returned {mfe.NumberOfOperands} rows")
                    records = []
                    headers = {}
                    for i, spec in enumerate(rows, 1):
                        row = mfe.GetOperandAt(i)
                        if str(row.Type) != spec["type"]:
                            raise RuntimeError(f"{name}: row {i} became {row.Type}")
                        if spec["type"] not in headers:
                            headers[spec["type"]] = [str(row.GetOperandCell(c).Header).strip() for c in columns]
                        v = float(row.Value)
                        records.append([spec["type"], spec["params"], spec["target"], spec["weight"],
                                        _finite(v), _finite(float(row.Contribution))])
                    output["groups"][name] = {"rows": records, "merit": _finite(value), "headers": headers}
            finally:
                mfe.LoadMeritFunction(str(original))
            staged = Path(tmp) / "math.json"
            staged.write_text(json.dumps(output, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf8")
            staged.replace(DEST / f"{case}.json")
