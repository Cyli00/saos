"""用 folded 处方记录坐标断点的主光线偏心、倾角和参数拾取。"""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from optim_truth import ROOT, _cell, _install
from rtc.zmx import decode_zmx_bytes
from saos.prescription import normalize

OUTPUT = ROOT / "rtc" / "optim2" / "posed-solves.json"


def surface_prefix(text, index):
    return text.split(f"\nSURF {index}\n", 1)


def _lens(zos, family):
    lens = json.loads((ROOT / "cases" / "folded.json").read_text(encoding="utf8"))
    if family == "refracted":
        lens["ray_aiming"] = "real"
        lens["surfaces"][-1]["thickness"] = -21
        lens["surfaces"].append({"type": "CoordinateBreak", "thickness": -15})
    zos.build(normalize(lens))


def _read(path):
    return "\n".join(decode_zmx_bytes(path.read_bytes()).splitlines()) + "\n"


def record(zos):
    cases, bases = {}, {}
    with TemporaryDirectory() as directory:
        base, saved = [Path(directory) / name for name in ("base.zmx", "solved.zmx")]
        for family, index in (("fold", 4), ("refracted", 7)):
            _lens(zos, family)
            zos.export_native(base)
            bases[family] = _read(base)
            for order in (0, 1):
                targets = [(n,) for n in range(1, 5)] + [(1, 2, 3, 4), ()] if family == "fold" else [(1, 2, 3, 4)]
                for target in targets:
                    zos.load(base)
                    for i, value in enumerate((.3, -.16, 45 if family == "fold" else 3, 2.4, -1.25), 1):
                        zos.set_param(f"{index}.par{i}", value)
                    _cell(zos, index, "Par6").IntegerValue = order
                    for i in target:
                        _install(zos, index, f"Par{i}", "PickupChiefRay", {"Field": 2, "Wavelength": 1 if i % 2 else 0})
                    if not target:
                        _install(zos, index, "Par3", "SurfacePickup", {"Surface": 2, "ScaleFactor": .95, "Offset": 1})
                    zos.export_native(saved)
                    block = surface_prefix(surface_prefix(_read(saved), index)[1], index + 1)[0]
                    states = []
                    for upstream in (45., 43., 46.):
                        zos.set_param("2.par3", upstream)
                        values = [zos.get_param(f"{index}.par{i}") for i in (1, 2, 3, 4)]
                        states.append([upstream, *values])
                    label = f"{family}/order{order}/" + ("".join(map(str, target)) or "pickup")
                    cases[label] = {"family": family, "index": index, "surface": block, "states": states}
        with NamedTemporaryFile(dir=OUTPUT.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            temporary.write_text(json.dumps({"bases": bases, "cases": cases}, separators=(",", ":")) + "\n", encoding="utf8")
            temporary.replace(OUTPUT)
        finally:
            temporary.unlink(missing_ok=True)
