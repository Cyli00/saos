"""用 iris 处方记录材料、局部环境、热拾取和多波长实光线的 OpticStudio 真值。"""

import json
import tempfile
from contextlib import ExitStack
from pathlib import Path

from rtc.zmx import decode_zmx_bytes

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DIRECTORY = FIXTURES / "rtc" / "grin_material"
WAVES = (.38, .4, .42, .435, .456, .4861, .51, .542, .582, .5876, .624, .6563, .68, .715, .81, .86, .92, .945)
ENVIRONMENTS = ((20., 1., False), (20., 1., True), (20., .28, True), (-24., .59, True), (68., 1.22, True))
GLASSES = ("WP13-S2", "WP13-EX", "517640", "805254", "WP13TAB.ZTG", "WP13T1.ZTG", "WP13T2.ZTG", "WP13T3.ZTG", "WP13T4.ZTG")
RAY_KEYS = ("error", "vignette", "x", "y", "z", "l", "m", "n")


def _measure(z, surfaces):
    n = int(z.system.SystemData.Wavelengths.NumberOfWavelengths)
    indices = {str(s): [z.operand("INDX", s, w, []) for w in range(1, n + 1)] for s in surfaces}
    rows = [[w, hx, hy, px, py] for w in range(1, n + 1)
            for hx, hy, px, py in ((0., 0., .2, .35), (.2, .35, -.3, .12))]
    image = z.surface_count() - 1
    rays = z.trace_batch(rows, image)
    if any(rays.error):
        raise ValueError(f"batch trace failed: {rays.error}")
    return {"index": indices, "rays": [row + list(x) for row, x in zip(rows, zip(*(getattr(rays, k).tolist() for k in RAY_KEYS)))]}


def _save_lens(z, work):
    z.export_native(work)
    return decode_zmx_bytes(work.read_bytes())


def _set_waves(z):
    waves = z.system.SystemData.Wavelengths
    while waves.NumberOfWavelengths > 1:
        waves.RemoveWavelength(waves.NumberOfWavelengths)
    waves.GetWavelength(1).Wavelength = WAVES[0]
    for wavelength in WAVES[1:]:
        waves.AddWavelength(wavelength, 1.)
    waves.GetWavelength(WAVES.index(.5876) + 1).MakePrimary()


def _prepare_glasses(z, closer):
    directory = Path(z.app.GlassDir)
    for name in ("WP13MAT.AGF", *(g for g in GLASSES if g.endswith(".ZTG"))):
        installed = directory / name
        data = (DIRECTORY / name).read_bytes()
        if installed.exists():
            raise FileExistsError(f"recording needs exclusive use of {installed}")
        if installed.suffix == ".AGF":
            binary = installed.with_suffix(".BGF")
            if binary.exists():
                raise FileExistsError(binary)
            closer.callback(binary.unlink, missing_ok=True)
        with installed.open("xb") as output:
            closer.callback(installed.unlink, missing_ok=True)
            output.write(data)
    z.app.UpdateFileLists()


def _local(z, work):
    z.load(FIXTURES / "cases" / "iris.zmx")
    z.make_thermal([-15., 65.], 18.7)
    mce = z.system.MCE
    kinds = z.zosapi().Editors.MCE.MultiConfigOperandType
    for j, values in ((1, (28., 5., 52.)), (2, (.85, .49, 1.1))):
        r = mce.GetOperandAt(j)
        for c, v in enumerate(values, 1):
            r.GetOperandCell(c).DoubleValue = v
    insert = next(j for j in range(1, mce.NumberOfOperands + 1)
                  if mce.GetOperandAt(j).Param1 == 2 and str(mce.GetOperandAt(j).TypeName) == "CRVT")
    for kind, vals in (("PRES", (1., .77, .62)), ("TEMP", (20., -15., 65.))):
        row = mce.InsertNewOperandAt(insert)
        row.ChangeType(getattr(kinds, kind))
        for c, val in enumerate(vals, 1):
            row.GetOperandCell(c).DoubleValue = val
    z.select_configuration(1)
    text = _save_lens(z, work)
    z.load(work)
    out = []
    for c in range(1, z.configuration_count() + 1):
        z.select_configuration(c)
        sample = _measure(z, range(1, z.surface_count() - 1))
        sample["geometry"] = [[z.system.LDE.GetSurfaceAt(s).Radius, z.system.LDE.GetSurfaceAt(s).Thickness]
                              for s in range(1, z.surface_count() - 1)]
        sample["geometry"] = [[r if r != float("inf") else "Infinity", t] for r, t in sample["geometry"]]
        out.append(sample)
    return {"zmx": text, "configurations": out}


def _local_medium(z, name, work):
    z.load(FIXTURES / "cases" / "iris.zmx")
    z.system.SystemData.Environment.AdjustIndexToEnvironment = True
    mce = z.system.MCE
    kinds = z.zosapi().Editors.MCE.MultiConfigOperandType
    data = (("TEMP", 62.), ("PRES", .32), ("GLSS", name), ("TEMP", -18.), ("PRES", .89))
    for j, (kind, value) in enumerate(data, 1):
        row = mce.GetOperandAt(j) if j <= mce.NumberOfOperands else mce.AddOperand()
        row.ChangeType(getattr(kinds, kind))
        cell = row.GetOperandCell(1)
        if kind == "GLSS":
            row.Param1 = 1
            cell.Value = value
        else:
            cell.DoubleValue = value
    text = _save_lens(z, work)
    z.load(work)
    return {"zmx": text, **_measure(z, [1, 2])}


def _bulk(z, name):
    z.load(FIXTURES / "cases" / "iris.zmx")
    _set_waves(z)
    front = z.system.LDE.GetSurfaceAt(1)
    front.Material = name
    out = []
    for thickness in (4., 12.5):
        front.Thickness = thickness
        for i, w in enumerate(WAVES, 1):
            first = z.operand("CODA", 1, i, [1, 0])
            interface = z.operand("CODA", 2, i, [1, 2])
            total = z.operand("CODA", 2, i, [1, 0])
            out.append([w, thickness, first, interface, total])
    return out


def _expansion(z, name, work):
    z.load(FIXTURES / "cases" / "iris.zmx")
    z.system.LDE.GetSurfaceAt(1).Material = name
    z.make_thermal([65.], 18.7)
    text = _save_lens(z, work)
    z.load(work)
    rows = []
    for c in (1, 2):
        z.select_configuration(c)
        surf = z.system.LDE.GetSurfaceAt(1)
        rows.append([surf.Radius, surf.Thickness])
    return {"zmx": text, "geometry": rows}


def record(z):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as closer:
        _prepare_glasses(z, closer)
        work = Path(tmp) / "iris-material.zmx"
        results = {}
        for name in GLASSES:
            z.load(FIXTURES / "cases" / "iris.zmx")
            z.system.SystemData.MaterialCatalogs.AddCatalog("WP13MAT")
            _set_waves(z)
            surf = z.system.LDE.GetSurfaceAt(1)
            surf.Material = name
            env = z.system.SystemData.Environment
            rows = []
            for temperature, pressure, adjust in ENVIRONMENTS:
                env.AdjustIndexToEnvironment = adjust
                env.Temperature = temperature
                env.Pressure = pressure
                z.system.UpdateStatus()
                if str(surf.Material) != name:
                    raise ValueError(f"OpticStudio rejected {name}: {surf.Material}")
                sample = _measure(z, [1])
                if max(sample["index"]["1"]) < 1.01:
                    raise ValueError(f"no material dispersion for {name}")
                rows.append(sample)
            results[name] = {"zmx": _save_lens(z, work), "environments": rows}
        result = {"source": f"OpticStudio {z.identity()['version']} ZOS-API, iris.zmx, INDX and batch real rays",
                  "wavelengths": WAVES, "environments": ENVIRONMENTS, "materials": results, "local": _local(z, work),
                  "bulk": {name: _bulk(z, name) for name in ("WP13TAB.ZTG", "WP13T3.ZTG")},
                  "expansion": {name: _expansion(z, name, work) for name in ("517640", "WP13TAB.ZTG")},
                  "local_media": {name: _local_medium(z, name, work) for name in ("", "WP13TAB.ZTG", "517640", "N-BK7")}}
        with tempfile.NamedTemporaryFile("w", dir=DIRECTORY, delete=False, encoding="utf-8") as out:
            json.dump(result, out, allow_nan=False, separators=(",", ":"))
        Path(out.name).replace(DIRECTORY / "truth.json")
