"""用同一镀膜双胶合镜记录 GPRT 和独立展开镜头的 CODA 通量。"""

import copy
from pathlib import Path
from tempfile import TemporaryDirectory

import case_variants
from record_rays import _save
from rtc import zmx
from saos import prescription


def record(zos):
    original = case_variants.base("sequential")
    a, b, c = original["surfaces"]
    for s in (a, b):
        s["coating"] = "SPLIT"
    zos.build(prescription.normalize(original))
    density = 3
    pupil = [((x + .5) / density, (y + .5) / density)
             for y in range(-density, density) for x in range(-density, density)
             if (x + .5)**2 + (y + .5)**2 <= density**2]
    with TemporaryDirectory() as folder:
        file = Path(folder) / "ghost.zmx"
        zos.export_native(file)
        data = {"source": "OpticStudio 24.1 public GPRT and CODA (unpolarized intensity)", "pair": [2, 1],
                "density": density, "pupil": pupil, "zmx": zmx.decode_zmx_bytes(file.read_bytes())}
        data["GPRT"] = [zos.operand("GPRT", 2, 1, [0., 0., x, y]) for x, y in pupil]
        data["nominal_CODA"] = [zos.operand("CODA", 0, 2, [1, 8, x, y]) for x, y in pupil]
        folded = copy.deepcopy(original)
        c = dict(c, thickness=zos.system.LDE.GetSurfaceAt(3).Thickness)
        c.pop("solves")
        folded["surfaces"] = [a, dict(b, material="MIRROR", thickness=-a["thickness"]),
                              dict(a, material="MIRROR", stop=False), b, c]
        zos.build(prescription.normalize(folded))
        data["folded_CODA"] = [zos.operand("CODA", 0, 2, [1, 8, x, y]) for x, y in pupil]
        zos.export_native(file)
        data["folded_zmx"] = zmx.decode_zmx_bytes(file.read_bytes())
    dest = case_variants.CASES.parent / "rtc" / "beams2" / "ghost"
    dest.mkdir(parents=True, exist_ok=True)
    _save(dest / "sequential_split.json", data)
