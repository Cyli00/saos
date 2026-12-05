"""以 sequential 双胶合镜为母本，记录梯度介质两端的光线、光程及两轴近轴量。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import case_variants

from saos import prescription

FIXTURES = Path(__file__).parent / "fixtures" / "rtc" / "grin"
STEPS = (.04, .4, .83, 2., 4.)
VARIANTS = {
    "rod": ("Gradient1", {2: 1.6, 3: -.02}, ""),
    "rod_linear": ("Gradient1", {2: 1.59, 3: -.017, 4: .003}, ""),
    "radial12": ("Gradient2", {2: 1.61, 3: -.014, 4: .00013, 5: -4.e-6, 6: 3.e-8,
                              7: -8.e-10, 8: 2.e-11}, ""),
    "cartesian": ("Gradient4", {2: 1.54, 3: .002, 4: -.009, 5: -.0031, 6: -.012,
                                7: .004, 8: -.00032}, ""),
    "tilted": ("Gradient5", {2: 1.58, 3: -.011, 4: .00017, 5: .003, 6: .00012,
                             7: -.00001, 8: 4.e-8, 9: .017, 10: -.024}, ""),
    "tilted_gk": ("Gradient5", {2: 1.58, 3: -.011, 4: .00017, 5: .003, 6: .00012,
                                7: -.00001, 8: 4.e-8, 9: .017, 10: -.024}, "GK"),
    "ars10": ("Gradient6", {}, "ARS10"),
    "spherical": ("Gradient7", {2: 1.58, 3: 51., 4: .003, 5: -.00023}, ""),
    "gradium": ("Gradium", {2: .73, 4: .09, 5: -.13, 6: .003, 7: -.006, 8: 3}, "G14SFN"),
    "selfoc": ("Gradient9", {2: .013, 3: -.008}, "SLS-2.0"),
    "bisymmetric": ("Gradient10", {2: 1.55, 3: .0053, 4: -.012, 5: -.00077,
                                   6: .00029, 7: -.000049, 8: .000003}, ""),
    "bisymmetric_gk": ("Gradient10", {2: 1.55, 3: .0053, 4: -.012, 5: -.00077,
                                      6: .00029, 7: -.000049, 8: .000003}, "GK"),
    "cartesian20": ("Gradient12", {2: 20, 3: 1.57, 4: .001, 5: -.0013, 6: .002,
                                   7: -.008, 8: -.014, 9: .00022, 10: 6.e-5, 11: -3.e-5,
                                   12: 2.2e-6, 61: 2.e-12, 62: -1.e-12, 63: -1.e-15}, ""),
    "cartesian20_gk": ("Gradient12", {2: 20, 3: 1.57, 4: .001, 5: -.0013, 6: .002,
                                      7: -.008, 8: -.014, 9: .00022, 61: 2.e-12,
                                      62: -1.e-12, 63: -1.e-15}, "GK"),
    "singlet": ("Gradient3", {2: 1.56, 3: -.012, 4: .00019, 5: -1.3e-6,
                              6: .002, 7: -.00026, 8: 1.2e-5}, ""),
}
RAYS = [(wave, *ray) for wave in (1, 2, 3) for ray in (
    (0., 0., 0., 0.), (0., 0., .2, .35), (.65, -.43, .2, .35),
    (.23, .65, -.55, .42), (0., .8, 0., -.77))]


def _prescription(name, step):
    kind, params, _ = VARIANTS[name]
    data = case_variants.base("sequential")
    data["title"] = f"sequential {name} GRIN variant"
    data["aperture"]["value"] = .65 if name in ("ars10", "selfoc") else 4.
    front, back, last = data["surfaces"]
    front.update(type=kind, radius="inf" if name == "rod" else 61.5, material="",
                 params={f"par{k}": v for k, v in {1: step, **params}.items()})
    back.update(radius="inf" if name == "rod" else -44., material="", thickness=3.)
    last.update(radius="inf", thickness=4.)
    del last["solves"]
    return prescription.normalize(data)


def _sample(zos):
    from record_truth import _cells

    trace = {str(i): _cells(zos.trace_batch(RAYS, i)) for i in (1, 2, 4)}
    for target, rays in trace.items():
        if any(row[0] for row in rays):
            raise RuntimeError(f"OpticStudio failed to trace to surface {target}: {rays}")
    path = {str(i): [zos.operand("OPTH", i, w, list(ray)) for w, *ray in RAYS] for i in (1, 2, 4)}
    paraxial = [[i, w, *ray, *(zos.operand(op, i, w, list(ray)) for op in ("PARX", "PARY", "PATX", "PATY"))]
                for i in (1, 2, 4) for w, *ray in RAYS]
    first_order = {op: [zos.operand(op, 0, w, []) for w in (1, 2, 3)] for op in ("EFFL",)}
    first_order.update({op: zos.operand(op, 0, 0, []) for op in ("EXPP", "EXPD", "ENPP", "EPDI")})
    indices = _indices(zos)
    return {"trace": trace, "opth": path, "paraxial": paraxial, "first_order": first_order, "indices": indices}


def _indices(zos):
    lde = zos.system.LDE
    return {"semi": [float(lde.GetSurfaceAt(i).SemiDiameter) for i in (1, 2)],
            "thickness": float(lde.GetSurfaceAt(1).Thickness),
            "values": [[zos.operand(f"I{j}VA", 1, wave, []) for j in range(1, 7)] for wave in (1, 2, 3)]}


def _gradium_axes(zos):
    row = zos.system.LDE.GetSurfaceAt(1)
    columns = zos.zosapi().Editors.LDE.SurfaceColumn
    for parameter in (4, 5, 6, 7):
        row.GetSurfaceCell(getattr(columns, f"Par{parameter}")).DoubleValue = 0.
    zos.system.SystemData.Wavelengths.AddWavelength(.58756, 1.)
    indices = {}
    for name in ("G14SFP", "G14SFN"):
        row.Material = name
        if str(row.Material) != name:
            raise ValueError(f"OpticStudio rejected Gradium glass {name}")
        samples = []
        for fraction in (0., .23, .57, .89, 1.):
            row.GetSurfaceCell(columns.Par2).DoubleValue = fraction*5.8
            samples.append([fraction, *(zos.operand("I1VA", 1, w, []) for w in (1, 2, 3, 4))])
        indices[name] = samples
    return indices


def _environment(zos, native, folder):
    from record_truth import _cells

    rays = [(w, *r) for w in (1, 2, 3) for r in ((0., .2, .23, .45), (.35, -.13, .37, -.28))]

    def sample():
        waves = (1, 2, 3)
        result = {op: [zos.operand(op, 1, w, []) for w in waves] for op in ("INDX", "I1VA")}
        result["EFFL"] = [zos.operand("EFFL", 0, w, []) for w in waves]
        result["paraxial"] = [[zos.operand(op, 4, w, r) for op in ("PARX", "PARY", "PATX", "PATY")]
                              for w, *r in rays]
        result["trace"] = {str(i): _cells(zos.trace_batch(rays, i)) for i in (1, 2, 4)}
        result["opth"] = {str(i): [zos.operand("OPTH", i, w, r) for w, *r in rays] for i in (1, 2, 4)}
        return result

    zos.load(native)
    env = zos.system.SystemData.Environment
    rows = []
    for t, p, adjust in ((20., 1., False), (-34., .32, False), (-34., .32, True), (48., 1.3, True)):
        env.AdjustIndexToEnvironment = adjust
        env.Temperature, env.Pressure = t, p
        zos.system.UpdateStatus()
        rows.append({"environment": [t, p, adjust], **sample()})
    mce = zos.system.MCE
    kinds = zos.zosapi().Editors.MCE.MultiConfigOperandType
    name = str(zos.system.LDE.GetSurfaceAt(1).Material)
    for j, (kind, value) in enumerate((("TEMP", 62.), ("PRES", .32), ("GLSS", name),
                                       ("TEMP", -18.), ("PRES", .89)), 1):
        row = mce.GetOperandAt(j) if j <= mce.NumberOfOperands else mce.AddOperand()
        row.ChangeType(getattr(kinds, kind))
        if kind == "GLSS":
            row.Param1 = 1
            row.GetOperandCell(1).Value = value
        else:
            row.GetOperandCell(1).DoubleValue = value
    local = folder / "local.zmx"
    zos.export_native(local)
    zos.load(local)
    return {"rays": rays, "global": rows, "local": {"zmx": local.read_text(encoding="utf-16"), **sample()}}


def record(zos, name, directory=FIXTURES, *, steps=None):
    """从公开 ZOS-API 保存的镜头重载采样，各步长使用同一母本和相同的归一化光线。"""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        folder = Path(temp)
        if steps is None:
            steps = (.17,)
            if name in ("rod", "singlet"):
                steps = STEPS
            elif name in ("gradium", "tilted", "tilted_gk", "bisymmetric", "bisymmetric_gk", "cartesian20", "cartesian20_gk"):
                steps = (.04, .17, .4)
        for step in steps:
            stem = f"{name}-{step:g}"
            native = folder / f"{stem}.zmx"
            zos.build(_prescription(name, step))
            glass = VARIANTS[name][2]
            if glass:
                row = zos.system.LDE.GetSurfaceAt(1)
                row.Material = glass
                if str(row.Material) != glass:
                    raise ValueError(f"OpticStudio rejected {glass} on {name}")
            zos.export_native(native)
            zos.load(native)
            ref = _sample(zos)
            data = {"source": "OpticStudio 24.1 ZOS-API", "case": "sequential", "variant": name,
                    "step": step, "zmx": native.read_text(encoding="utf-16"), "rays": RAYS, **ref}
            if step == .17 and name in ("gradium", "cartesian20", "cartesian20_gk"):
                data["index_probes"] = []
                for thickness, radius in ((.13, .27), (1.23, .91), (2.58, 1.71), (4.62, 2.3)):
                    for i in (1, 2):
                        row = zos.system.LDE.GetSurfaceAt(i)
                        row.SemiDiameterCell.MakeSolveFixed()
                        row.SemiDiameter = radius
                    zos.system.LDE.GetSurfaceAt(1).Thickness = thickness
                    data["index_probes"].append(_indices(zos))
            dest = folder / f"{stem}.json"
            dest.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
            dest.replace(directory / dest.name)
            if stem in ("rod-0.4", "tilted_gk-0.17", "gradium-0.17"):
                probes = directory / "probes"
                probes.mkdir(exist_ok=True)
                sample = folder / f"{stem}-environment.json"
                sample.write_text(json.dumps(_environment(zos, native, folder), separators=(",", ":"),
                                             allow_nan=False) + "\n", encoding="utf-8")
                sample.replace(probes / sample.name)
            if stem == "gradium-0.17":
                zos.load(native)
                probes = directory / "probes"
                probes.mkdir(exist_ok=True)
                sample = folder / "gradium-axial-indices.json"
                sample.write_text(json.dumps(_gradium_axes(zos), allow_nan=False) + "\n", encoding="utf-8")
                sample.replace(probes / sample.name)
