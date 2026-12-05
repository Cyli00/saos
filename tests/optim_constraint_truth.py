"""录制 OpticStudio 镜头数据约束的实际参数列与评价函数行值。"""

from __future__ import annotations

import json
import tempfile
from datetime import date
from pathlib import Path

from rtc.textio import decode_text
from saos import prescription

ROOT = Path(__file__).parent / "fixtures"
TARGET = ROOT / "rtc" / "optim" / "constraints.json"
RANGE = "MNCA MNCG MNCT MXCA MXCG MXCT MNCV MXCV MNEA MNEG MNET MXEA MXEG MXET XNEA XNEG XNET XXEA XXEG XXET MNSD MXSD OMMI OMMX MNAB MNIN MNPD MXAB MXIN MXPD MNDT MXDT".split()
SINGLE = "ETGT ETLT ETVA FTGT FTLT DMGT DMLT DMVA TTGT TTLT TTVA OMSD BLTH STHI GTCE GCOS".split()
SUMS = "TGTH TMAS VOLU CVOL".split()


def _prescription(case):
    src = "sequential" if case in ("asphere", "model") else case
    p = json.loads((ROOT / "cases" / f"{src}.json").read_text(encoding="utf-8"))
    clear = [5.5, 3.5, 4.3] if src == "sequential" else ([45, 10.5, 8.5, 9.5] if src == "reflective" else [6, 7, 3.5, 4, 5, 2.5, 4, 5])
    for surface, radius in zip(p["surfaces"], clear, strict=True):
        surface.pop("solves", None)
        surface["semi_diameter"] = radius
        surface["mech_semi_diameter"] = radius + 1.2
    if case == "asphere":
        p["surfaces"][0].update(type="EvenAspheric", params={"par2": -0.004, "par3": 0.00015})
    if case == "model":
        p["surfaces"][0]["material"] = {"model": {"nd": 1.7, "vd": 40, "dpgf": 0.02}}
    return prescription.normalize(p)


def _headers(z, names):
    enums = z.zosapi().Editors.MFE
    mfe = z.system.MFE
    row = mfe.AddOperand()
    table = {}
    for name in names:
        if not hasattr(enums.MeritOperandType, name):
            continue
        row.ChangeType(getattr(enums.MeritOperandType, name))
        headers = [str(row.GetOperandCell(getattr(enums.MeritColumn, f"Param{j}")).Header).strip() for j in range(1, 9)]
        table[name] = headers
    return table


def _rows(headers):
    rows = []
    for name, cols in headers.items():
        ranges = [(1, 1), (2, 2), (3, 3), (1, 3)] if name in RANGE + SUMS else [(1, 1), (2, 2), (3, 3)]
        modes = [0, 1] if "Mode" in cols else [0]
        zones = [0, 0.45] if "Zone" in cols else [0]
        codes = [0, 1] if "Code" in cols else [0]
        for lo, hi in ranges:
            for mode in modes:
                for zone in zones:
                    for code in codes:
                        values = {"Surf": lo, "Surf1": lo, "Surf2": hi, "Mode": mode, "Zone": zone, "Code": code, "X": 1.25, "Y": -0.75, "": 0}
                        args = [values[col] for col in cols]
                        while args and args[-1] == 0:
                            args.pop()
                        targets = [-500, 500] if name in RANGE or name.endswith(("LT", "GT")) else [0]
                        for target in targets:
                            rows.append({"type": name, "params": args, "target": target})
    return rows


def record(zos):
    result = {"source": "OpticStudio 24.1 ZOS-API MFE", "date": date.today().isoformat(), "cases": {}}
    with tempfile.TemporaryDirectory() as directory:
        for case in ("sequential", "reflective", "asphere", "model", "iris"):
            zos.build(_prescription(case))
            path = Path(directory) / f"{case}.zmx"
            zos.export_native(path)
            if "columns" not in result:
                result["columns"] = _headers(zos, SINGLE + RANGE + SUMS)
            rows = _rows(result["columns"])
            zos.merit_clear()
            zos.merit_append(rows)
            actual = zos.merit_rows()
            cells = []
            for spec, observed in zip(rows, actual, strict=True):
                if spec["type"] != observed["type"] or spec["target"] != observed["target"]:
                    raise RuntimeError((spec, observed))
                cells.append([spec["type"], spec["params"], spec["target"], observed["value"]])
            result["cases"][case] = {"zmx": decode_text(path.read_bytes()), "rows": cells}
    _save(TARGET, result)


def _save(target, data):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        temp = Path(directory) / target.name
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(target)


def record_extra(zos):
    normalized = _prescription("sequential")
    normalized["surfaces"][0].update(type="Biconic", params={"par1": 90.0, "par2": -0.3})
    normalized["configurations"] = [{"operand": "THIC", "params": [2], "values": [2.0, 4.0, 1.0], "vary": False}]
    zos.build(normalized)
    headers = _headers(zos, SINGLE + RANGE + SUMS + ["ZTHI", "DSAG", "DCRV", "DSLP"])
    rows = []
    for op in ("ETVA", "BLTH", "TTVA"):
        for code in range(5 if op == "BLTH" else 4):
            rows.append({"type": op, "params": [1, 0, code] if op == "BLTH" else [1, code]})
    for op in ("MNET", "MXET", "XNET", "XXET", "MNSD", "MNCV", "MNCT"):
        for lo, hi in ((0, 0), (1, 0), (1, 1), (1, 3)):
            for zone in (0, -0.45, 1.2) if "Zone" in headers[op] else (0,):
                rows.append({"type": op, "params": [lo, hi, zone], "target": -500 if op.startswith(("MX", "XX")) else 500})
    rows += [{"type": "STHI", "params": [1, 0, 4.5, 1, mode]} for mode in (0, 1)]
    rows += [{"type": "ZTHI", "params": [1, 3], "target": t} for t in (0, 1, 5)]
    data = {"columns": headers}
    with tempfile.TemporaryDirectory() as directory:
        dest = Path(directory) / "biconic.zmx"
        zos.export_native(dest)
        data["zmx"] = decode_text(dest.read_bytes())
    zos.merit_clear()
    positions = zos.merit_append(rows)
    measured = {r["row"]: r for r in zos.merit_rows()}
    vals = [measured[j] for j in positions]
    data["rows"] = [[spec["type"], spec["params"], spec.get("target", 0), meas["value"]] for spec, meas in zip(rows, vals, strict=True)]
    data["direct"] = []
    for name in sorted(set(SINGLE + RANGE + SUMS + ["ZTHI"]) & set(headers)):
        for n in (1, 2):
            args = [n, n] if name in RANGE + SUMS + ["ZTHI"] else [n, 0]
            v = zos.operand(name, *args, [])
            data["direct"].append([name, args, v])
    _save(TARGET.with_name("constraints_extra.json"), data)
    _record_sampling(zos)
    _record_glass_distance(zos)


def _volume_variants():
    flat = ("standard", float("inf"), 0, {})
    even = ("EvenAspheric", float("inf"), 0, {})
    for order in range(1, 5):
        yield f"even_r{2 * order}", (*even[:3], {f"par{order}": 10.0**(-1 - order)}), flat, (5, 5, 5, 5)
    yield "even_plane_unequal", even, flat, (5, 3, 7, 4)
    yield "conic", ("standard", 35, -1, {}), ("standard", -40, -2, {}), (5, 5, 5, 5)
    yield "biconic_plane_unequal", ("Biconic", float("inf"), 0, {}), flat, (5, 3, 7, 4)
    for order in (2, 3, 4):
        yield f"aperture_asphere_r{2 * order}", (*even[:3], {f"par{order}": 10.0**(-1 - order)}), flat, (5.5, 3.5, 6.7, 4.7)
    cylinder = ("Biconic", 35.0, -1.0, {})
    parabola = ("standard", 35.0, -1.0, {})
    biconic_plane = ("Biconic", float("inf"), 0, {})
    for name, front, back, radii in [
        ("aperture_taper", cylinder, flat, (5, 3, 5, 3)),
        ("aperture_flat_rim", biconic_plane, parabola, (5, 3, 7, 4)),
        ("aperture_reverse", cylinder, flat, (3, 5, 4, 7)),
        ("aperture_unequal", cylinder, flat, (5.5, 3.5, 6.7, 4.7)),
    ]:
        yield name, front, back, radii
    profiles = {
        "perimeter_6": [(10.0153725220574, -0.255140242864272, 17.84623367320822, -3.290052175423609),
                        (8.96639378281768, -7.89154957129148, 50.648944736371156, -0.640432815328424)],
        "perimeter_25": [(13.0815481222394, -1.21262068682764, -8.216409564273436, -8.884570985235865),
                         (13.846642457121698, -1.8968854737218, -12.770433449138434, -3.8991095019520197)],
        "perimeter_26": [(7.2987800759040695, -3.90782842303313, 6.779806820585469, -0.5889321167057151),
                         (18.9221653052245, -4.13294787805083, 7.835998878054521, -2.8816017982661677)],
    }
    for name, surfaces in profiles.items():
        front, back = [("Biconic", ry, ky, {"par1": rx, "par2": kx}) for ry, ky, rx, kx in surfaces]
        yield name, front, back, (5, 5, 5, 5)


def _record_sampling(zos):
    cases = {}
    with tempfile.TemporaryDirectory() as directory:
        for name, front, back, radii in _volume_variants():
            p = _prescription("sequential")
            for i, (kind, radius, conic, params) in enumerate((front, back)):
                p["surfaces"][i].update(type=kind, radius=radius, conic=conic, params=params,
                                        semi_diameter=radii[i], mech_semi_diameter=radii[i + 2])
            zos.build(p)
            path = Path(directory) / f"{name}.zmx"
            zos.export_native(path)
            specs = [{"type": "VOLU", "params": [1, 1, 0, mode], "target": 0} for mode in (0, 1)]
            if not name.startswith("aperture_"):
                specs += [{"type": op, "params": [1, 1], "target": t} for op, t in (("XNET", 500), ("XXET", -500))]
            zos.merit_clear()
            zos.merit_append(specs)
            cases[name] = {"zmx": decode_text(path.read_bytes()), "rows": [
                [sp["type"], sp["params"], sp["target"], m["value"]] for sp, m in zip(specs, zos.merit_rows(), strict=True)]}
    _save(TARGET.with_name("volume.json"), {"source": "OpticStudio 24.1 ZOS-API MFE", "cases": cases})


def _record_glass_distance(zos):
    p = _prescription("model")
    p["surfaces"][1]["material"] = {"model": {"nd": 1.55, "vd": 42.0, "dpgf": -0.004}}
    zos.build(p)
    specs = [{"type": "RGLA", "params": [lo, hi, *weights], "target": t}
             for lo, hi in ((1, 1), (2, 2), (3, 3), (1, 3))
             for weights in ([], [1, 1, 1], [0.5, 0.1, 4], [4, 1e-4, 100], [0, 1e-4, 100])
             for t in (-1, 0, 0.01, 10)]
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "model.zmx"
        zos.export_native(path)
        zos.merit_clear()
        zos.merit_append(specs)
        _save(TARGET.with_name("glass_distance.json"), {
            "zmx": decode_text(path.read_bytes()), "rows": [
                [sp["type"], sp["params"], sp["target"], actual["value"]] for sp, actual in zip(specs, zos.merit_rows(), strict=True)]})
