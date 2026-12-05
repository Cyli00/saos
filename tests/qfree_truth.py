"""录制 Q-Type Freeform 各幂阶的独立项、混合处方与近轴读数。"""

import json
import math
import tempfile
from pathlib import Path

import numpy as np

import case_variants
import surface_truth
from rtc import zmx
from saos import prescription
from saos.backend import rtc_lens


FULL_PROBES = (5, 6, 7, 8, 10, 12, 20)
POWERS = range(5, 21)
PROBES = {f"QFREEFORM_probe{power}": power for power in POWERS}
MIXED = {f"QFREEFORM_mixed{power}": power for power in POWERS if power != 8}


def _variant(power, mixed):
    kind, base = surface_truth.VARIANTS["QFREEFORM_high"]
    params = {i: v for i, v in base.items() if i < 13}
    params[3] = power
    if mixed:
        count = ((power + 1)*(power + 2))//2 - 2
        amplitude = 4.2e-4 if power in (5, 6, 7, 10, 12) else 2e-5
        for i in range(count):
            if i % 5 == 0 or i == count - 1:
                params[13+i] = amplitude * math.cos(i)
    return kind, params


VARIANTS = {**{k: _variant(p, False) for k, p in PROBES.items()},
            **{k: _variant(p, True) for k, p in MIXED.items()}}


def _points(power):
    if power not in FULL_PROBES:
        return []
    xy = [(1.3, -2.4), (-3., 2.), (3.8, 3.5), (5., 0.), (.2, -.15), (0., 0.)]
    if power >= 10:
        xy.extend((.2 + 4.9*i/(power//2+2), -.15) for i in range(1, power//2+3))
    return xy


def _modes(zos, xy):
    row = zos.system.LDE.GetSurfaceAt(1)
    columns = zos.zosapi().Editors.LDE.SurfaceColumn
    params = [spec["par"] for spec in zos.surface_params(1)
              if spec["par"] >= 13 and (xy or spec["name"].startswith("a(1,"))]
    data = []
    for par in [0, *params]:
        cell = row.GetSurfaceCell(getattr(columns, f"Par{par}")) if par else None
        if cell is not None:
            cell.DoubleValue = .001
        try:
            values = [par, .001 if par else 0., zos.operand("EFFL", 0, 2, [])]
            for x, y in xy:
                nx, ny, nz = (zos.operand(op, 1, 0, [x, y]) for op in ("NORX", "NORY", "NORZ"))
                values.extend((zos.sag(1, x, y), -nx/nz, -ny/nz))
            data.append(values)
        finally:
            if cell is not None:
                cell.DoubleValue = 0.
    return data


def record(zos, name, directory, cells, *, rtc_roundtrip=False):
    if name in MIXED:
        return surface_truth.record(zos, name, directory, cells, variant=VARIANTS[name])
    power = PROBES[name]
    kind, params = VARIANTS[name]
    lens = case_variants.base("sequential")
    del lens["surfaces"][2]["solves"]
    lens["surfaces"][0].update(type=kind, conic=-.3, params={f"par{i}": v for i, v in params.items()})
    zos.build(prescription.normalize(lens))
    xy = _points(power)
    modes = _modes(zos, xy)
    data = dict(source="OpticStudio 24.1 ZOS-API", variant=name, points=xy, modes=modes)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        folder = Path(tmp)
        if rtc_roundtrip:
            native = folder / "native.zmx"
            zos.export_native(native)
            dest = folder / "rtc.zmx"
            rtc_lens.write(zmx.parse(native), dest)
            zos.load(dest)
            np.testing.assert_allclose(_modes(zos, xy), modes, rtol=1e-9, atol=1e-12)
        out = folder / f"{name}.json"
        out.write_text(json.dumps(data, allow_nan=False, separators=(",", ":"))+"\n", encoding="utf-8")
        out.replace(directory / out.name)
