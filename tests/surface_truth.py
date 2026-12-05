"""从 sequential 双胶合处方变更第一面，记录 OpticStudio 的局部面形、真实光线和主波长焦距。"""

from __future__ import annotations

import json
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
    "BINARY_1": ("Binary1", {2: 4e-6, 13: 12, 14: 5, 15: 0.1, 17: -3.2, 18: 0.7, 19: -2.4, 26: 0.62}),
    "BINARY_2": ("Binary2", {2: 4e-6, 13: 4, 14: 5, 15: -5.7, 16: 1.3, 18: -0.85}),
    "FZERNPHA": ("ZernikeFringePhase", {13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "SZERNPHA": ("ZernikeStandardPhase", {13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "AZERNPHA": ("ZernikeAnnularPhase", {2: 0.3, 13: 9, 14: 5, 15: 0.3, 16: -0.012, 18: 0.41, 23: 0.005}),
    "HOLOGRM1": ("Hologram1", {1: 0.42, 2: 1.02, 3: -550, 4: -0.76, 5: 0.61, 6: -650, 7: 0.532, 8: 1}),
    "HOLOGRM2": ("Hologram2", {1: 0.42, 2: 1.02, 3: -550, 4: -0.76, 5: 0.61, 6: 650, 7: 0.532, 8: -1}),
    "FRESNELS": ("Fresnel", {1: 8e-5, 2: 2e-6, 4: -1e-11}),
    "QED_TYPE_bfs_high": ("QTypeAsphere", {13: 0, 14: 16, 15: 4.8, 16: 0.025, 19: 0.003, 26: 0.0008, 31: -0.00001}),
    "QED_TYPE_con_high": ("QTypeAsphere", {13: 1, 14: 16, 15: 4.8, 16: 0.025, 19: 0.003, 26: 0.0008, 31: -0.00001}),
    "QED_TYPE_bfs_base": ("QTypeAsphere", {13: 0, 14: 2, 15: 4.8}),
    "QED_TYPE_con_base": ("QTypeAsphere", {13: 1, 14: 2, 15: 4.8}),
    "QFREEFORM": ("QTypeFreeform", {1: 0.2, 2: -0.15, 3: 4, 4: 5.2, 13: 0.0008, 14: 0.0002, 16: -0.003}),
    "OFFAXISCF": ("OffAxisConicFreeform", {13: 2.4, 14: 9, 15: 5, 16: 0.0004, 18: 0.002, 19: -0.0009, 24: 0.0007}),
}


DIFFRACTIVE = {"DGRATING", "BINARY_1", "BINARY_2", "FZERNPHA", "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2", "FRESNELS"}


def _sample(zos, rays, grid_xy, cells, name):
    grid = []
    for x, y in grid_xy:
        height = zos.operand("SSAG", 1, 1, [x, y])
        nx, ny, nz = (zos.operand(key, 1, 0, [x, y]) for key in ("NORX", "NORY", "NORZ"))
        grid.append([x, y, height, -nx / nz, -ny / nz])
    trace = {str(i): cells(zos.trace_batch(rays, i)) for i in (1, 4)}
    data = {"effl": zos.operand("EFFL", 0, 2, []), "grid": grid, "trace": trace}
    if name in DIFFRACTIVE:
        data["opdx"] = [zos.operand("OPDX", 0, wave, ray) for wave, *ray in rays]
        data["plen"] = [zos.operand("PLEN", 1, 4, ray) for wave, *ray in rays if wave == 2]
    return data


def record(zos, name, directory, cells):
    surface_type, parameters = VARIANTS[name]
    p = case_variants.base("sequential")
    del p["surfaces"][2]["solves"]
    p["surfaces"][0].update(type=surface_type, conic=-0.3, params={f"par{k}": v for k, v in parameters.items()})
    if surface_type in ("Tilted", "ParaxialXY", "Conjugate", "Polynomial"):
        del p["surfaces"][0]["radius"]
        del p["surfaces"][0]["conic"]
    if surface_type == "ChebyShv":
        del p["surfaces"][0]["conic"]
    zos.build(prescription.normalize(p))
    if name == "XASPHERE" and zos.vary(1, "par254", True) != "Variable":
        raise ValueError("OpticStudio did not mark the degree-480 coefficient variable")
    rays = [[w, hx, hy, px, py] for w in (1, 2, 3) for hx, hy in ((0, 0), (0.3, -0.6))
            for px, py in ((0, 0), (-0.6, 0.8), (0.33, 0.46), (0.95, 0), (0, -0.95))]
    grid_xy = [(x, y) for y in (-3, -1.5, 0, 1.5, 3) for x in (-3, -1.5, 0, 1.5, 3)]
    grid_xy.extend([(5, 0), (0, -5), (3, 4), (-4, -3)])
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as folder:
        native = Path(folder) / "native.zmx"
        zos.export_native(native)
        native_text = zmx.decode_zmx_bytes(native.read_bytes())
        data = {"source": "OpticStudio 24.1 ZOS-API", "variant": name, "zmx": native_text, "rays": rays,
                **_sample(zos, rays, grid_xy, cells, name)}
        exchange = Path(folder) / "exchange.zmx"
        rtc_lens.write(zmx.parse_text(native_text), exchange, carried=rtc_lens.carried_lines(native_text))
        zos.load(exchange)
        if name == "XASPHERE":
            column = zos.zosapi().Editors.LDE.SurfaceColumn.Par254
            if str(zos.system.LDE.GetSurfaceAt(1).GetSurfaceCell(column).GetSolveData().Type) != "Variable":
                raise ValueError("OpticStudio lost the variable degree-480 coefficient on reload")
        replay = _sample(zos, rays, grid_xy, cells, name)
        np.testing.assert_allclose(replay["effl"], data["effl"], rtol=1e-12)
        np.testing.assert_allclose(replay["grid"], data["grid"], atol=1e-12, rtol=0)
        for key in ("opdx", "plen"):
            if key in data:
                np.testing.assert_allclose(replay[key], data[key], atol=1e-8, rtol=0)
        for i in replay["trace"]:
            np.testing.assert_allclose(replay["trace"][i], data["trace"][i], atol=1e-11, rtol=0)
        dest = Path(folder) / "result.json"
        dest.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")) + "\n", encoding="utf-8")
        dest.replace(directory / f"{name}.json")
