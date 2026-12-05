"""从 sequential 双胶合处方变更第一面，记录 OpticStudio 的局部面形、真实光线和主波长焦距。"""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

import case_variants
import numpy as np
from rtc import zmx
from saos import prescription
from saos.backend import rtc_lens

VARIANTS = {
    "ODDASPHE": ("OddAsphere", {2: 0.0003, 3: -0.00002, 8: 2e-9}),
    "XASPHERE": ("ExtendedAsphere", {13: 240, 14: 5, 15: 0.014, 16: -0.008, 21: 0.007, 254: 0.00002}),
    "XOSPHERE": ("ExtendedOddAsphere", {13: 240, 14: 5, 16: 0.015, 17: -0.007, 21: 0.001, 254: -0.00003}),
    "XPOLYNOM": ("ExtendedPolynomial", {13: 230, 14: 5, 17: 0.01, 18: -0.005, 19: -0.004, 26: 0.003, 244: 0.0002}),
    "XPOLYNOM_low": ("ExtendedPolynomial", {13: 12, 14: 5, 17: 0.01, 18: -0.005, 19: -0.004, 26: 0.003}),
    "QED_TYPE_bfs": ("QTypeAsphere", {13: 0, 14: 4, 15: 5.4, 16: 0.025, 17: -0.003, 18: 0.005, 19: 0.003}),
    "QED_TYPE_con": ("QTypeAsphere", {13: 1, 14: 4, 15: 5.4, 16: 0.025, 17: -0.003, 18: 0.005, 19: 0.003}),
    "TILTSURF": ("Tilted", {1: -0.012, 2: 0.018}),
    "FZERNSAG": ("ZernikeFringeSag", {2: 8e-6, 9: 0.15, 10: -0.2, 13: 37, 14: 4.5,
                                        15: 0.02, 16: 0.003, 18: -0.004, 20: 0.004, 29: -0.001, 51: 0.001}),
    "SZERNSAG": ("ZernikeStandardSag", {2: 8e-6, 9: 0.15, 10: -0.2, 13: 231, 14: 4.5,
                                          15: 0.02, 16: 0.003, 18: -0.004, 20: 0.004, 29: -0.001, 245: 0.001}),
    "BICONICZ": ("BiconicZernike", {1: 73, 2: -0.4, 3: 12, 4: 4.5, 14: 0.00015, 30: -0.00012,
                                      45: 0.02, 46: 0.003, 48: -0.004, 50: 0.004, 56: 0.001}),
    "TOROIDAL": ("Toroidal", {1: 72, 2: 0.0003, 3: -3e-6, 13: 12, 14: 4.5, 15: 0.02, 16: 0.003,
                                18: -0.004, 20: 0.004, 26: 0.001}),
    "SUPERCON": ("Superconic", {13: 4, 14: 0.0004, 15: 0.00002, 16: 0.000003, 17: 4e-8}),
    "ALTERNAT": ("AlternateEven", {1: 0.0003, 2: -1e-6}),
    "ALTERNAO": ("AlternateOdd", {2: 0.0003, 3: -0.00002}),
    "CONJUGAT": ("Conjugate", {1: 0.8, 2: -0.5, 3: 90, 4: -0.4, 5: 0.2, 6: 45}),
    "IRREGULA": ("Irregular", {1: 0.08, 2: -0.12, 3: 0.1, 4: -0.2, 5: 0.005, 6: -0.003, 7: 0.002, 8: 11}),
    "AZERNSAG": ("AnnularZernikeSag", {2: 8e-6, 13: 0.3, 14: 17, 15: 4.5, 16: 0.02, 17: 0.003,
                                         19: -0.004, 21: 0.004, 30: -0.001, 32: 0.001}),
    "POLYNOMI": ("Polynomial", {1: 0.009, 2: 4e-6, 3: -4e-8, 4: 7e-10, 5: 0.006, 6: -3e-6, 7: -9e-9, 8: 3e-10}),
    "CHEBYSHV": ("ChebyShv", {1: 5, 2: 4, 3: 6.1, 4: 5.7, 13: 0.001, 14: 0.005, 17: -0.008, 19: 0.003, 34: -0.0005}),
    "PARAX_XY": ("ParaxialXY", {1: 0.011, 2: 0.008}),
    "DGRATING": ("DiffractionGrating", {1: 0.025, 2: -1}),
    "RGRATING": ("RadialGrating", {1: 0.0002, 2: -4e-6, 13: 4, 14: 5, 15: 30, 16: -1.2, 18: 0.5}),
    "RGRATING_tangent": ("RadialGrating", {1: 0.0002, 2: -4e-6, 9: 1, 13: 4, 14: 5,
                                           15: 30, 16: -1.2, 18: 0.5}),
    "ELLIGRAT": ("EllipticalGrating1", {1: 0.025, 2: -1, 3: 0.013, 4: 0.017, 5: 64, 6: 0.6, 7: -0.05,
                                        8: 0.002, 9: 0.01, 10: -0.003, 13: 6, 14: 5, 17: 0.004, 18: 0.006, 20: 0.001}),
    "ELLIGRA2": ("EllipticalGrating2", {1: 0.025, 2: -1, 3: 0.013, 4: 0.017, 5: 64, 6: 6.5,
                                        13: 6, 14: 5, 17: 0.004, 18: 0.006, 20: 0.001}),
    "VARLSGRT": ("VariableLineSpaceGrating", {1: 1, 2: 140, 3: 0.88, 4: 0.891, 5: 0.55}),
    "TOROGRAT": ("ToroidalGrat", {1: 72, 2: 0.025, 3: -1}),
    "BINARY_1": ("Binary1", {2: 4e-6, 13: 12, 14: 5, 15: 0.1, 17: -3.2, 18: 0.7, 19: -2.4, 26: 0.62}),
    "BINARY_1_abs": ("Binary1", {2: 4e-6, 9: 1, 13: 12, 14: 5, 15: 0.1, 16: 0.28,
                                 17: -3.2, 18: 0.7, 19: -2.4, 20: 0.81, 26: 0.62}),
    "BINARY_2": ("Binary2", {2: 4e-6, 13: 4, 14: 5, 15: -5.7, 16: 1.3, 18: -0.85}),
    "BINARY_2_dormant": ("Binary2", {2: 4e-6, 13: 1, 14: 5, 15: -80.0}),
    "FZERNPHA": ("ZernikeFringePhase", {13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "SZERNPHA": ("ZernikeStandardPhase", {13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "AZERNPHA": ("ZernikeAnnularPhase", {2: 0.3, 13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "HOLOGRM1": ("Hologram1", {1: 0.42, 2: 1.02, 3: -550, 4: -0.76, 5: 0.61, 6: -650, 7: 0.532, 8: 1}),
    "HOLOGRM2": ("Hologram2", {1: 0.42, 2: 1.02, 3: -550, 4: -0.76, 5: 0.61, 6: 650, 7: 0.532, 8: -1}),
    "FRESNELS_second": ("Fresnel", {1: 8e-5, 2: 2e-6}),
    "FRESNELS": ("Fresnel", {1: 8e-5, 2: 2e-6, 4: -1e-11}),
    "QED_TYPE_bfs_high": ("QTypeAsphere", {13: 0, 14: 16, 15: 4.8, 16: 0.025, 19: 0.003, 26: 0.0008, 31: -0.00001}),
    "QED_TYPE_con_high": ("QTypeAsphere", {13: 1, 14: 16, 15: 4.8, 16: 0.025, 19: 0.003, 26: 0.0008, 31: -0.00001}),
    "QED_TYPE_bfs_base": ("QTypeAsphere", {13: 0, 14: 2, 15: 4.8}),
    "QED_TYPE_con_base": ("QTypeAsphere", {13: 1, 14: 2, 15: 4.8}),
    "QFREEFORM_high": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 8, 4: 4.9, 13: 0.0008, 15: -0.0001,
                                          17: 0.0004, 22: 0.0003, 23: -0.0002, 29: 0.0001, 42: -0.0005, 55: 0.0002}),
    "QFREEFORM": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 4, 4: 5.2, 13: 0.0008, 14: 0.0002, 16: -0.003}),
    "QFREEFORM_mixed": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 4, 4: 4.9, 13: 0.0008,
                                         14: 0.0002, 16: -0.003, 20: -0.00042, 25: 0.0001}),
    "QFREEFORM_probe": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 4, 4: 4.9}),
    "QFREEFORM_probe3": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 3, 4: 4.9}),
    "QFREEFORM_mixed3": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 3, 4: 4.9, 13: 0.0008,
                                          15: -0.00042, 16: -0.003, 20: 0.0001}),
    "OFFAXISCF": ("OffAxisConicFreeform", {13: 2.4, 14: 9, 15: 5, 16: 0.0004, 18: 0.002, 19: -0.0009, 24: 0.0007}),
    "TOROIDAL_negative": ("Toroidal", {1: -72, 2: 0.0003, 3: -3e-6, 13: 12, 14: 4.5, 15: 0.02,
                                        16: 0.003, 18: -0.004, 20: 0.004, 26: 0.001}),
    "CHEBYSHV_edge": ("ChebyShv", {1: 14, 2: 14, 3: 4.75, 4: 3.0, 13: 0.0004, 27: 0.001,
                                    29: 0.0002, 235: -0.0000001, 236: 0.0000002}),
}


GRATINGS = {"RGRATING", "RGRATING_tangent", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "TOROGRAT"}
DIFFRACTIVE = GRATINGS | {"DGRATING", "BINARY_1", "BINARY_1_abs", "BINARY_2", "FZERNPHA", "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2", "FRESNELS", "FRESNELS_second"}


def _sample(zos, rays, grid_xy, cells, name, surface):
    grid = []
    for x, y in grid_xy:
        height = zos.operand("SSAG", surface, 1, [x, y])
        nx, ny, nz = (zos.operand(key, surface, 0, [x, y]) for key in ("NORX", "NORY", "NORZ"))
        grid.append([x, y, height, -nx / nz, -ny / nz])
    planes = (1, 2, 3, 4) if name in ("ALTERNAT", "ALTERNAO") else (surface, 4)
    trace = {str(i): cells(zos.trace_batch(rays, i)) for i in planes}
    data = {"effl": zos.operand("EFFL", 0, 2, []), "grid": grid, "trace": trace}
    if name in ("CONJUGAT", "ELLIGRAT", "VARLSGRT"):
        pupils = [0., .0001, .0002, .0004, .001, 1.] if name == "CONJUGAT" else [0., .0001, .0002, .0004, 1., -1.]
        data["paraxial"] = [[i, py, *(zos.operand(op, i, 2, [0., 0., 0., py]) for op in ("PARY", "PATY"))]
                            for i in (1, 2, 3, 4) for py in pupils]
    if name == "CHEBYSHV_edge":
        data["outside_sag"] = [[x, y, zos.operand("SSAG", surface, 1, [x, y])]
                               for x, y in ((4.7500001, 0), (0, -3.0000001), (4.9, 0))]
    if name in GRATINGS:
        data["sphs"] = [[x, y, zos.operand("SPHS", surface, 1, [x, y])] for x, y in grid_xy]
    if name in ("ALTERNAT", "ALTERNAO"):
        data["plen_segments"] = [[zos.operand("PLEN", 1, i, ray) for wave, *ray in rays if wave == 2]
                                 for i in (2, 3, 4)]
    if name in ("QFREEFORM_probe", "QFREEFORM_probe3"):
        row = zos.system.LDE.GetSurfaceAt(surface)
        columns = zos.zosapi().Editors.LDE.SurfaceColumn
        data["modes"] = []
        for parameter in (p["par"] for p in zos.surface_params(surface) if p["par"] >= 13):
            cell = row.GetSurfaceCell(getattr(columns, f"Par{parameter}"))
            cell.DoubleValue = 0.001
            try:
                readings = [parameter, 0.001, zos.operand("EFFL", 0, 2, [])]
                for x, y in ((1.3, -2.4), (-3, 2), (3.8, 3.5), (5, 0), (0.2, -0.15), (0, 0)):
                    nx, ny, nz = [zos.operand(op, surface, 0, [x, y]) for op in ("NORX", "NORY", "NORZ")]
                    readings.extend((x, y, zos.sag(surface, x, y), -nx/nz, -ny/nz))
                data["modes"].append(readings)
            finally:
                cell.DoubleValue = 0.0
    if name in DIFFRACTIVE or name == "PARAX_XY":
        data["opdx"] = [zos.operand("OPDX", 0, wave, ray) for wave, *ray in rays]
        data["plen"] = [zos.operand("PLEN", 1, 4, ray) for wave, *ray in rays if wave == 2]
    return data


def _record_dormant_binary(zos, name, directory, cells):
    kind, params = VARIANTS[name]
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    p["surfaces"][1].update(type=kind, params={f"par{k}": v for k, v in params.items()})
    zos.build(prescription.normalize(p))
    rays = [[wave, hx, hy, px, py] for wave in (1, 2, 3) for hx, hy in ((0, 0), (0.3, -0.6))
            for px, py in ((0, 0), (-0.6, 0.8), (0.33, 0.46), (0.95, 0), (0, -0.95))]

    def measure():
        return {
            "firstorder": {op: zos.operand(op, 0, 2, []) for op in ("EFFL", "ENPP", "EXPP", "EXPD")},
            "trace": {str(i): cells(zos.trace_batch(rays, i)) for i in (2, 4)},
        }

    with tempfile.TemporaryDirectory(dir=directory) as folder:
        folder = Path(folder)
        seed = folder / "one_term.zmx"
        zos.export_native(seed)
        measured = {}
        text = seed.read_text(encoding="utf-16")
        block = re.search(r"(?ms)^SURF 2\s*$.*?(?=^SURF 3\s*$)", text)
        if block is None:
            raise ValueError("Binary 2 native seed has no surface 2 block")
        changed, n = re.subn(r"(?m)^(\s*XDAT 1\s+)\S+", r"\g<1>0", block[0])
        if n != 1:
            raise ValueError("Binary 2 native seed has no unique term-count record")
        edited = text[:block.start()] + changed + text[block.end():]
        manual = folder / "zero_terms_with_A1.zmx"
        manual.write_text(edited, encoding="utf-16")
        zos.load(manual)
        measured["edited"] = measure()
        saved = folder / "opticstudio_saved.zmx"
        zos.export_native(saved)
        zos.load(saved)
        measured["saved"] = measure()
        data = {"source": "OpticStudio 24.1 ZOS-API", "variant": name, "surface": 2, "rays": rays,
                "edited_zmx": edited, "saved_zmx": saved.read_text(encoding="utf-16"), **measured}
        result = folder / "result.json"
        result.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
        result.replace(directory / f"{name}.json")


def record(zos, name, directory, cells, *, variant=None):
    if name == "BINARY_2_dormant":
        return _record_dormant_binary(zos, name, directory, cells)
    surface_type, parameters = VARIANTS[name] if variant is None else variant
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    surface = 2 if name == "FRESNELS_second" else 1
    element = p["surfaces"][surface - 1]
    element.update(type=surface_type, params={f"par{k}": v for k, v in parameters.items()})
    if surface == 1:
        element["conic"] = -0.3
    if surface_type in ("Tilted", "ParaxialXY", "Conjugate", "Polynomial", "EllipticalGrating1", "EllipticalGrating2", "VariableLineSpaceGrating"):
        del element["radius"]
        del element["conic"]
    if surface_type == "ChebyShv":
        del element["conic"]
    zos.build(prescription.normalize(p))
    if name == "XASPHERE" and zos.vary(1, "par254", True) != "Variable":
        raise ValueError("OpticStudio did not mark the degree-480 coefficient variable")
    rays = [[w, hx, hy, px, py] for w in (1, 2, 3) for hx, hy in ((0, 0), (0.3, -0.6))
            for px, py in ((0, 0), (-0.6, 0.8), (0.33, 0.46), (0.95, 0), (0, -0.95))]
    if name == "BINARY_1_abs":
        rays.extend([2, 0, 0, px, py] for px in (-0.5, 0, 0.5) for py in (-0.4, 0, 0.4))
    if name == "CHEBYSHV_edge":
        rays.extend([2, 0, 0, x/5, y/5] for x, y in ((4.75, 0), (4.7500001, 0), (-4.7499999, 0),
                                                      (0, 3), (0, -3.0000001)))
    grid_xy = [(x, y) for y in (-3, -1.5, 0, 1.5, 3) for x in (-3, -1.5, 0, 1.5, 3)]
    grid_xy.extend([(5, 0), (0, -5), (3, 4), (-4, -3)])
    if name == "CHEBYSHV_edge":
        grid_xy = [(x, y) for x, y in grid_xy if abs(x) <= parameters[3] and abs(y) <= parameters[4]]
    if surface_type in ("Toroidal", "BiconicZernike"):
        grid_xy.extend((r, 0) for r in (4.4999999, 4.5, 4.5000001))
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        native = Path(folder) / "native.zmx"
        zos.export_native(native)
        native_text = zmx.decode_zmx_bytes(native.read_bytes())
        data = {"source": "OpticStudio 24.1 ZOS-API", "variant": name, "zmx": native_text, "rays": rays,
                **_sample(zos, rays, grid_xy, cells, name, surface)}
        if surface != 1:
            data["surface"] = surface
        exchange = Path(folder) / "exchange.zmx"
        rtc_lens.write(zmx.parse_text(native_text), exchange, carried=rtc_lens.carried_lines(native_text))
        zos.load(exchange)
        if name == "XASPHERE":
            column = zos.zosapi().Editors.LDE.SurfaceColumn.Par254
            if str(zos.system.LDE.GetSurfaceAt(1).GetSurfaceCell(column).GetSolveData().Type) != "Variable":
                raise ValueError("OpticStudio lost the variable degree-480 coefficient on reload")
        replay = _sample(zos, rays, grid_xy, cells, name, surface)
        np.testing.assert_allclose(replay["effl"], data["effl"], rtol=1e-12)
        np.testing.assert_allclose(replay["grid"], data["grid"], atol=1e-12, rtol=0)
        for key in ("opdx", "plen", "outside_sag", "sphs", "modes", "plen_segments"):
            if key in data:
                np.testing.assert_allclose(replay[key], data[key], atol=1e-8, rtol=0)
        for i in replay["trace"]:
            np.testing.assert_allclose(replay["trace"][i], data["trace"][i], atol=1e-11, rtol=0)
        dest = Path(folder) / "result.json"
        dest.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
        dest.replace(directory / f"{name}.json")
