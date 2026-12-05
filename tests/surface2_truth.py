"""由 sequential 双胶合镜生成第二批曲面处方，并通过公开 ZOS-API 复核另存文件。"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import case_variants
import qfree_truth
import numpy as np
from saos import prescription
from saos.backend import rtc_lens
from rtc import zmx

VARIANTS = {
    **qfree_truth.VARIANTS,
    "POLYNOMI_angle": ("Polynomial", {1: .006}),
    "POLYNOMI_second": ("Polynomial", {1: .009, 2: 4e-6, 3: -4e-8, 4: 7e-10,
                                        5: .006, 6: -3e-6, 7: -9e-9, 8: 3e-10}),
    "GRID_SAG": ("GridSag", {2: -2e-6}),
    "GRID_SAG_bare": ("GridSag", {2: -.00003}),
    "GRID_SAG_auto": ("GridSag", {2: -2e-6}),
    "GRID_SAG_linear": ("GridSag", {2: -2e-6}),
    "GRID_PHA": ("GridPhase", {}),
    "GRID_PHA_bare": ("GridPhase", {}),
    "GRID_SAG_zern": ("GridSag", {2: -2e-6, 13: 6, 14: 5.7, 15: .002, 16: -.003, 18: .006, 20: -.004}),
    "GRID_PHA_shear": ("GridPhase", {}),
    "GRID_PHA_pixel": ("GridPhase", {}),
    "GRID_PHA_linear": ("GridPhase", {}),
    "CUSPLINE": ("CubicSpline", {1: 0.002, 2: -0.003, 3: 0.004, 4: 0.001, 5: -0.006,
                                  6: 0.009, 7: 0.014, 8: 0.019}),
    "XCUSPLIN": ("ExtendedCubicSpline", {13: 6, 14: 0.86, 15: 0.002, 16: -0.003, 17: 0.004,
                                          18: 0.001, 19: -0.006, 20: 0.009}),
    "PERIODIC": ("Periodic", {1: 0.01, 2: 0.12, 3: -0.075}),
    "ODDCOSIN": ("OddCosine", {14: 0.0003, 15: -0.00002, 29: 1, 30: 5, 31: 0.01,
                               32: 1.3, 33: 0.23, 34: -0.15}),
    "BINARY_3": ("Binary3", {1: 65, 2: -0.5, 3: 2.3, 4: 6, 5: 1, 6: -1, 13: 1,
                             14: -0.0007, 15: 0.063, 16: 0.0003, 17: -0.04}),
    "BINARY_4": ("Binary4", {1: 2, 2: 2, 3: 2, 13: 2.3, 14: 61.5, 15: -0.3, 16: 1, 17: 0.002,
                              19: 0.08, 21: 6, 22: 70, 23: -0.4, 24: -1, 25: -0.001, 27: 0.04}),
    "ZONEPLAT": ("ZonePlate", {1: 0, 2: 1.1, 3: 0.545, 13: 3, 14: 0.0002, 15: 0.0001, 16: -0.0001}),
    "ABCDSURF": ("ABCD", {1: 1.05, 2: 0.09, 3: -0.004, 4: 0.96, 5: 0.98, 6: -0.06, 7: -0.007, 8: 1.02}),
    "RETROREF": ("RetroReflect", {}),
    "RETROREF_mirror": ("RetroReflect", {}),
}

FRESNEL = {1: .00074, 2: -.000013, 13: 3, 14: -.0243, 15: .35,
           16: -.0013, 17: .000018, 18: 1.3e-7}
VARIANTS.update({
    "XFRESNEL": ("ExtendedFresnel", FRESNEL),
    "CFRESNEL": ("CylinderFresnel", FRESNEL),
    "GEN_FRES": ("GeneralizedFresnel", {1: .00074, 2: -.000013, 13: 8, 14: 4.8, 15: .002, 16: -.006,
                                        17: .012, 18: -.008, 19: -.022, 20: .003, 21: -.002, 22: .004}),
    "BINARY_3_break": ("Binary3", {**VARIANTS["BINARY_3"][1], 8: 1, 13: 2,
                                   18: .00002, 19: .004, 20: -.00001, 21: -.006}),
    "BINARY_4_multi": ("Binary4", {**VARIANTS["BINARY_4"][1], 1: 3, 21: 3.7, 29: 5., 30: -80.,
                                   31: .4, 32: 2., 33: -.0011, 34: .0002, 35: -.033, 36: .012}),
    "POLYNOMI_mirror_second": VARIANTS["POLYNOMI_second"],
    "ZONEPLAT_linear": ("ZonePlate", {1: 1, 2: 1.1, 3: .545, 13: 3, 14: .5, 15: -.3, 16: .1}),
})

for base in ("CFRESNEL", "XFRESNEL", "GEN_FRES", "ZONEPLAT_linear"):
    VARIANTS[base+"_second"] = VARIANTS[base]

PHASE = {"Binary3", "Binary4", "GridPhase", "ZonePlate"}


def _dat(phase, automatic):
    unit = 25.4 if phase or automatic else 1.0
    scale = 300.0 if phase else 1.0
    lines = [f"7 5 {1.6/unit:.17g} {2.4/unit:.17g} {2 if unit == 25.4 else 0} "
             f"{0.375/unit:.17g} {-0.25/unit:.17g}"]
    for i in range(5):
        for j in range(7):
            u, v = j-3, 2-i
            h = scale*(0.004+0.002*u-0.003*v+0.0009*u*v+0.0007*u*u-0.0004*v**3)
            dx = scale*(0.002+0.0002*u-0.001*v)
            dy = scale*(-0.001-0.0003*v+0.0007*u)
            dxy = scale*(0.0001+0.00003*u)
            if automatic:
                dx = dy = dxy = 0.
            values = (h, dx*unit, dy*unit, dxy*unit**2) if phase else (h/unit, dx, dy, dxy*unit)
            lines.append(" ".join(format(a, ".17g") for a in values) + f" {int(i == 1 and j == 2)}")
    return "\n".join(lines)+"\n"


def _sample(zos, name, rays, cells):
    kind = VARIANTS[name][0]
    surface = 2 if name.endswith("_second") else 1
    xy = [(0, 0), (1.3, -2.4), (-3, 2), (2.6, 1.8), (-3.5, -2.2), (4, 1), (-4.6, 0),
          (0, 5.1), (5.2, 0), (0.375, -0.25), (-1.225, 2.15), (1.975, -2.65),
          (-4.425001, 0), (-4.425, 0), (-4.424999, 0), (5.174999, 0), (5.175, 0), (5.175001, 0)]
    if kind in ("CubicSpline", "ExtendedCubicSpline"):
        xy += [(r, 0) for r in (0.1, 0.6, 0.86, 1.72, 3.125, 4.375, 4.999999, 5, 5.001, 5.16, 5.8)]
    if kind in ("Binary3", "Binary4", "ZonePlate"):
        boundaries = (1.1, 2.2, 3.3) if kind == "ZonePlate" else (2.3, 3.7, 5., 6.)
        xy += [(r + delta, 0) for r in boundaries for delta in (-1e-8, 0., 1e-8)]
    grid = []
    for x, y in xy:
        h = zos.operand("SSAG", surface, 1, [x, y])
        nx, ny, nz = [zos.operand(k, surface, 0, [x, y]) for k in ("NORX", "NORY", "NORZ")]
        if nz:
            grid.append([x, y, h, -nx/nz, -ny/nz])
    res = {"effl": zos.operand("EFFL", 0, 2, []), "grid": grid,
           "trace": {str(i): cells(zos.trace_batch(rays, i)) for i in (surface, 4)}}
    if kind == "ABCD":
        res["paraxial"] = [[wave, *ray, *(zos.operand(op, 1, wave, list(ray)) for op in ("PARX","PARY","PATX","PATY"))]
                           for wave in (1, 2, 3) for ray in ((0,0,.6,.8), (.3,-.6,.6,.8),
                                                               (0,0,0,.8), (0,0,.6,0), (.3,-.6,0,0))]
    else:
        res["paraxial"] = [
            [i, hx, hy, px, py, *(zos.operand(op, i, 2, [hx, hy, px, py]) for op in ("PARX", "PARY", "PATX", "PATY"))]
            for i in (1, 4) for hx, hy in ((0., 0.), (.3, -.6)) for px, py in ((.6, .3), (-.4, .7))
        ]
    if kind in PHASE:
        res["sphs"] = [[x, y, zos.operand("SPHS", surface, 1, [x, y])] for x, y in xy]
        res["opdx"] = [zos.operand("OPDX", 0, wave, ray) for wave, *ray in rays]
        res["plen"] = [zos.operand("PLEN", 1, 4, ray) for wave, *ray in rays if wave == 2]
    if "Fresnel" in kind:
        res["opdx"] = [zos.operand("OPDX", 0, wave, ray) for wave, *ray in rays]
        res["plen"] = [zos.operand("PLEN", 1, 4, ray) for wave, *ray in rays if wave == 2]
    return res


def _check(before, after):
    for key in before:
        if key == "trace":
            for k in before[key]:
                np.testing.assert_allclose(before[key][k], after[key][k], atol=1e-10, rtol=0)
        else:
            np.testing.assert_allclose(before[key], after[key], atol=1e-8 if key == "opdx" else 1e-10, rtol=1e-12)


def record(zos, name, directory, cells, *, rtc_roundtrip=False):
    if name in qfree_truth.VARIANTS:
        return qfree_truth.record(zos, name, directory, cells, rtc_roundtrip=rtc_roundtrip)
    kind, params = VARIANTS[name]
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    surface = 2 if name.endswith("_second") else 1
    s = p["surfaces"][surface-1]
    s.update(type=kind, params={f"par{k}": v for k, v in params.items()})
    if kind in ("GridSag", "OddCosine", "Binary3") or "Fresnel" in kind:
        s["conic"] = -0.3
    if kind in ("CubicSpline", "ExtendedCubicSpline", "Periodic", "GridPhase", "Binary4", "ABCD", "RetroReflect", "ZonePlate", "Polynomial"):
        del s["radius"]
    if name in ("RETROREF_mirror", "POLYNOMI_mirror_second"):
        p["surfaces"][0]["material"] = "MIRROR"
        for mirror_row in p["surfaces"]:
            mirror_row["thickness"] = -mirror_row["thickness"]
    is_spline_dat = kind == "ExtendedCubicSpline"
    if is_spline_dat:
        s["params"] = {}
    zos.build(prescription.normalize(p))
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    rays = [[w, hx, hy, px, py] for w in (1, 2, 3) for hx, hy in ((0, 0), (.3, -.6))
            for px, py in ((0, 0), (-.6, .8), (.33, .46), (.95, 0), (0, -.95))]
    if name == "POLYNOMI_angle":
        rays.extend([2, angle/5, 0., x/5, 0.] for x, angle in
                    ((2.7, 5.72), (2.7, 5.75), (3.3, 10.04), (3.3, 10.06), (4.8, 15.8)))
    is_grid = kind in ("GridSag", "GridPhase") and not name.endswith("_bare")
    if kind == "CubicSpline":
        rays.extend([[2, 0., 0., 0., py] for py in (.999999, 1., 1.000001, 1.04, 1.12, 1.23)])
    if is_grid:
        rays.extend([[2, 0, 0, x/5, 0] for x in (-4.425001, -4.425, -4.424999, 5.174999, 5.175, 5.175001)])
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        folder = Path(tmp)
        if is_grid:
            import System

            phase = kind == "GridPhase"
            automatic = name.endswith("_auto")
            source = _dat(phase, automatic)
            filename = f"WP5b_{'phase' if phase else 'sag'}_{'auto' if automatic else 'given'}.DAT"
            path = folder/filename
            path.write_text(source, encoding="ascii")
            row = zos.system.LDE.GetSurfaceAt(1)
            lde = zos.zosapi().Editors.LDE
            props = (lde.ISurfaceGridPhase if phase else lde.ISurfaceGridSag)(row.SurfaceData)
            mode = 1 if name.endswith("_linear") else 2 if name.endswith("_pixel") else 0
            props.Interpolate = System.Enum.ToObject(props.Interpolate.GetType(), mode)
            if phase:
                props.DiffractOrder = -1.
                props.ShearDistance = -4.5 if name.endswith("_shear") else 0.
        elif is_spline_dat:
            filename = "WP5b_spline.DAT"
            source = "".join(f"{params[k]}\n" for k in range(13, 15 + int(params[13])))
            path = folder/filename
            path.write_text(source, encoding="ascii")
            row = zos.system.LDE.GetSurfaceAt(surface)
        if is_grid or is_spline_dat:
            if not row.ImportData.ImportDataFile(str(path)):
                raise ValueError(f"OpticStudio failed to import {filename}")
        native = folder/"native.zmx"
        zos.export_native(native)
        data = {"source": "OpticStudio 24.1 ZOS-API", "variant": name, "rays": rays,
                "zmx": native.read_text(encoding="utf-16")}
        if surface != 1:
            data["surface"] = surface
        imported = _sample(zos, name, rays, cells)
        if is_grid or is_spline_dat:
            path.unlink()
            data["dat"] = filename
        zos.load(native)
        before = _sample(zos, name, rays, cells)
        if is_grid:
            data["imported_effl"] = imported["effl"]
            np.testing.assert_allclose(imported["effl"], before["effl"], atol=1e-6, rtol=0)
            np.testing.assert_allclose(imported["paraxial"], before["paraxial"], atol=1e-8, rtol=0)
            _check({k: v for k, v in imported.items() if k not in ("effl", "paraxial")}, before)
        else:
            _check(imported, before)
        if rtc_roundtrip:
            rewritten = folder/"rtc.zmx"
            rtc_lens.write(zmx.parse_text(data["zmx"]), rewritten)
            zos.load(rewritten)
            _check(before, _sample(zos, name, rays, cells))
        dest = folder/f"{name}.json"
        dest.write_text(json.dumps({**data, **before}, allow_nan=False, separators=(",", ":"))+"\n", encoding="utf-8")
        if is_grid or is_spline_dat:
            path.write_text(source, encoding="ascii")
            path.replace(directory/filename)
        dest.replace(directory/dest.name)
