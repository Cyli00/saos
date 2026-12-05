"""用 ZOS-API 记录临时评价函数设置及跨结构单元格。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from record_math_operands import FIXTURES, _finite, _row
from saos.backend.zos import _mf_line, _read_mf, _write_mf

DEST = FIXTURES / "rtc" / "operands" / "state"
MCE = [{"operand": "THIC", "params": [1], "values": [4., 6.75], "vary": False},
       {"operand": "THIC", "params": [2], "values": [12., 17.5], "vary": False}]


def _groups(case):
    obs = [_row("WLEN", 0, 0), _row("EFFL", 0, 0), _row("REAY", 2, 0, 0., 0., 0., .5)]
    obs.extend([_row("WFNO"), _row("REAY", 2, 1, 0., 0., 0., .5), _row("REAY", 2, 3, 0., 0., 0., .5)])
    yield "prim", obs + [_row("PRIM", 0, 1)] + obs + [_row("PRIM", 0, 3)] + obs + [_row("CONF", 1)] + obs
    yield "prim_first", obs + [_row("PRIM", 1, 0)] + obs
    images = [_row("TOTR"), _row("REAY", 2, 2, 0., 0., 0., .5)]
    stop = 2 if case == "sequential" else 7
    for refocus in (0, 1):
        yield f"image{refocus}", images + [_row("IMSF", stop, refocus)] + images + [_row("IMSF", 0)] + images
    yield "mce", [_row(op, n, c, target=t) for op in ("MCOV", "MCOL", "MCOG")
                  for n in (1, 2) for c in (1, 2) for t in (1., 5.5, 21.)]
    yield "mce_bounds", [_row("CONF", 2)] + [_row("MCOV", n, c) for n, c in ((1, 0), (1, 3), (0, 1), (3, 1))]
    yield "construction", [_row("CMFV", n, c) for n in (0, 1, 2) for c in (0, 1)]
    yield "off", [_row("OOFF"), _row("CONS", target=2., weight=0.), _row("OPVA", 3)]
    rays = [_row("REAY", 2, 2, 0., 1., 0., .5)]
    rays.extend([_row("REAY", 2, 2, 0., hy, 0., .5) for hy in (.4, .5, .6)])
    yield "fields", rays + [_row("FDMO", 2, 0, 0., .4, 0., .07, 0., .12)] + rays + [_row("FDRE", 2)] + rays
    for param, name in ((stop, "set"), (0, "restore")):
        for weight in (0., 1., 3.):
            yield f"imsf_{name}_{int(weight)}", [_row("CONS", target=2., weight=0.),
                _row("IMSF", param, 0, target=.4, weight=weight), _row("OPVA", 2, target=1.)]
    if case == "iris":
        for refocus in (0, 1):
            yield f"imsf_prestop_{refocus}", images + [_row("IMSF", 2, refocus)] + images
    for kind in ("ENDX", "GOTO"):
        yield f"skip_{kind}", [_row("CONS", target=2., weight=0.), _row(kind, 5) if kind == "GOTO" else _row(kind),
                              _row("CMFV", 1, 0, target=3.), _row("OPVA", 2)]
    field_obs = [_row("TFNO", 2, 2), _row("CENY", 2, 2, 2., 0., 2.)]
    yield "field_table", field_obs + [_row("FDMO", 2, 0, 0., .2, 0., .07, 0., .12, weight=0.)] + field_obs + [_row("FDRE", 2)] + field_obs
    yield "primary_solve", [_row("CTVA", 3), _row("WFNO"), _row("PRIM", 0, 1, weight=0.),
                            _row("CTVA", 3), _row("WFNO"), _row("PRIM", 0, 3, weight=0.), _row("CTVA", 3), _row("WFNO")]
    yield "vig", rays + [_row("SVIG", 2)] + rays + [_row("CVIG")] + rays


def record(zos, probes=None):
    DEST.mkdir(parents=True, exist_ok=True)
    columns = [getattr(zos.zosapi().Editors.MFE.MeritColumn, f"Param{i}") for i in range(1, 9)]
    for case in ("sequential", "iris"):
        zos.load(FIXTURES / "cases" / f"{case}.zmx")
        zos._build_configurations(zos.zosapi(), MCE)
        mfe = zos.system.MFE
        out = {"source": "OpticStudio 24.1 MFE.CalculateMeritFunction", "case": case, "mce": MCE}
        groups = {False: {}, True: {}}
        with TemporaryDirectory(dir=DEST) as tmp:
            if not probes:
                saved = Path(tmp) / f"{case}.zmx"
                zos.system.SaveAs(str(saved))
                staged = Path(tmp) / "native.zmx"
                staged.write_bytes(saved.read_bytes())
                staged.replace(DEST / f"{case}.zmx")
            native = Path(tmp) / "probe.MF"
            mfe.SaveMeritFunction(str(native))
            header, _ = _read_mf(native)
            for group, rows in _groups(case):
                extra = group.startswith(("imsf_", "skip_")) or group in {"field_table", "primary_solve"}
                if probes is not None and extra != probes:
                    continue
                if rows[0]["type"] != "CONF":
                    rows = [_row("CONF", 1, weight=0.)] + rows
                zos.select_configuration(1)
                _write_mf(native, header, [_mf_line(spec, i) for i, spec in enumerate(rows, 1)])
                mfe.LoadMeritFunction(str(native))
                merit = _finite(float(mfe.CalculateMeritFunction()))
                readings, headers = [], {}
                for i, spec in enumerate(rows, 1):
                    row = mfe.GetOperandAt(i)
                    if str(row.Type) != ("BLNK" if spec["type"] == "OOFF" else spec["type"]):
                        raise RuntimeError(f"{case} {group} row {i} became {row.Type}")
                    headers[spec["type"]] = [str(row.GetOperandCell(c).Header).strip() for c in columns]
                    readings.append([spec["type"], spec["params"], spec["target"], spec["weight"], str(row.Type),
                                     _finite(float(row.Value)), _finite(float(row.Contribution))])
                result = {"rows": readings, "headers": headers, "merit": merit}
                if extra:
                    result["native_rows"] = [[str(r.Type), _finite(float(r.Target)), _finite(float(r.Weight)),
                                              _finite(float(r.Value))] for r in
                                             (mfe.GetOperandAt(j) for j in range(1, mfe.NumberOfOperands+1))]
                groups[extra][group] = result
            for extra, recorded in groups.items():
                if recorded:
                    staged = Path(tmp) / "state.json"
                    staged.write_text(json.dumps(dict(out, groups=recorded), ensure_ascii=False, allow_nan=False,
                                                 separators=(",", ":")), encoding="utf8")
                    staged.replace(DEST / (f"{case}_checks.json" if extra else f"{case}.json"))
