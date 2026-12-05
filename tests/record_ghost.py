"""用公开鬼像操作数和 LDE 单次折返工具分别记录双反射与单反射光线。"""

from itertools import combinations
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

import case_variants
from record_rays import _save
from rtc import zmx
from saos import prescription


CASES = ("sequential", "iris", "reflective", "folded", "mixed", "non_sequential")
RAYS = ((0., 0., 0., 1.), (0., 1., 0., 0.), (0., 0., .25, -.5), (.2, .3, -.5, .25))
COLUMNS = ("GPSX", "GPSY", "GPRX", "GPRY", "GPRT")


def _single(zos, path, first, wave):
    zos.load(path)
    editor = zos.system.LDE
    message = editor.RunTool_MakeDoublePass(first)
    if message is not None:
        return {"message": str(message.Text)}
    rows = []
    for folded in range(first + 1, editor.NumberOfSurfaces):
        surface = 2 * first + 1 - folded
        args = [0., 0., 0., 1.]
        rows.append([surface, zos.operand("PARY", folded, wave, args), zos.operand("PATY", folded, wave, args)])
    prescription = []
    for i in range(editor.NumberOfSurfaces):
        s = editor.GetSurfaceAt(i)
        radius, thickness, semi = (value if isfinite(value) else str(value) for value in (s.Radius, s.Thickness, s.SemiDiameter))
        prescription.append([i, radius, thickness, str(s.Material), bool(s.IsStop), semi])
    aperture = zos.system.SystemData.Aperture
    with TemporaryDirectory() as folder:
        native = Path(folder) / "single.zmx"
        zos.export_native(native)
        text = zmx.decode_zmx_bytes(native.read_bytes())
        result = zos.analysis("StandardSpot", {"Field": 1, "Wavelength": wave, "RayDensity": 6, "ReferTo": "Centroid"},
                              Path(folder) / "spot.txt")
        spot = result.get("spot", {}).get("rms_radius", [])
        radius = spot[0][0] if spot and spot[0] else None
    rays = zos.trace_batch([(wave, *ray) for ray in RAYS], editor.NumberOfSurfaces - 1)
    image_rays = {k: getattr(rays, k).tolist() for k in ("error", "vignette", "x", "y", "z", "l", "m", "n")}
    return {"zmx": text, "image_rays": image_rays, "image_centroid_rms_um": radius if radius is not None and isfinite(radius) else None,
            "columns": ["original_surface", "PARY", "PATY"], "return": rows,
            "aperture": [str(aperture.ApertureType), aperture.ApertureValue],
            "surface_columns": ["surface", "radius", "thickness", "material", "stop", "semi"], "surfaces": prescription}


def _image_shift(zos, image, wave, pairs):
    editor = zos.system.LDE
    probe = editor.InsertNewSurfaceAt(image)
    probe.Material = "N-BK7"
    n = zos.operand("INDX", image, wave, [])
    for key in ("shift_GPSY", "unit_height_GPSY"):
        if key == "unit_height_GPSY":
            aperture = zos.system.SystemData.Aperture
            aperture.ApertureType = zos.zosapi().SystemData.ZemaxApertureType.EntrancePupilDiameter
            aperture.ApertureValue = 2.
        for pair in pairs:
            heights = []
            for distance in (0., 5.):
                probe.Thickness = distance
                heights.append(zos.operand("GPSY", pair["first"], pair["second"], [0., 0., 0., 1.]))
            pair[key] = heights
    return {"material": "N-BK7", "n": n, "thickness": [0., 5.]}


def _sampled_image(zos, wave, image):
    first, second, density = 2, 1, 3
    count = image + 2 * (first - second + 1)
    rows = []
    for y in range(-density, density):
        for x in range(-density, density):
            px, py = (x + .5) / density, (y + .5) / density
            if px * px + py * py > 1.:
                continue
            ray = [0., 0., px, py]
            rows.append({"pupil": [px, py],
                         "nominal_xy": [zos.operand(op, image, wave, ray) for op in ("REAX", "REAY")],
                         "ghost_xy": [zos.operand(op, first, second, ray) for op in ("GPRX", "GPRY")],
                         "RAID": [zos.operand("RAID", i, wave, ray) for i in range(1, image + 1)],
                         "GAOI": [zos.operand("GAOI", first, second, [*ray, -i, 0]) for i in range(1, count + 1)]})
    return {"first": first, "second": second, "wave": wave, "density": density, "rows": rows}


def _mirror_diagnostics(zos):
    ray = [0., 0., 0., .5]
    result = []
    with TemporaryDirectory() as folder:
        for before, after in ((0, 0), (1, 0), (2, 0), (0, 1), (0, 2), (1, 1)):
            raw = case_variants.base("reflective")
            plane = {"radius": "inf", "thickness": 0., "material": "N-BK7"}
            raw["surfaces"][3:3] = [plane.copy() for _ in range(after)]
            raw["surfaces"][2:2] = [plane.copy() for _ in range(before)]
            zos.build(prescription.normalize(raw))
            native = Path(folder) / "reflective.zmx"
            zos.export_native(native)
            first, second = 4 + before + after, 2
            image = 5 + before + after
            count = image + 2 * (first - second + 1)
            result.append({"before": before, "after": after, "first": first, "second": second,
                           "zmx": zmx.decode_zmx_bytes(native.read_bytes()),
                           "GPSY": zos.operand("GPSY", first, second, ray), "GPRY": zos.operand("GPRY", first, second, ray),
                           "GAOI": [zos.operand("GAOI", first, second, [*ray, -i, 0]) for i in range(1, count + 1)]})
    return {"ray": ray, "cases": result}


def record(zos, names=()):
    dest = case_variants.CASES.parent / "rtc" / "beams"
    dest.mkdir(parents=True, exist_ok=True)
    for name in names or CASES:
        if name not in CASES:
            continue
        path = case_variants.CASES / f"{name}.zmx"
        zos.load(path)
        data = {"case": name, "source": "OpticStudio 24.1.0 ZOS-API", "mode": str(zos.system.Mode)}
        lens = zmx.parse(path)
        if data["mode"] == "Sequential" and any(s.type == "NONSEQCO" for s in lens.surfaces):
            data["unavailable"] = "24.1.0 GPIM on this NSC group terminated the OpticStudio process"
        elif data["mode"] == "Sequential":
            wave = lens.primary_wave
            indices = [abs(zos.operand("INDX", s.index, wave, [])) for s in lens.surfaces]
            image = lens.surfaces[-1].index
            surfaces = [s.index for s in lens.surfaces[1:] if s.index == image
                        or (not s.mirror and indices[s.index] != indices[s.index - 1])]
            pairs = []
            for second, first in combinations(surfaces, 2):
                pairs.append({"first": first, "second": second, "GPIM_mode1": zos.operand("GPIM", first, second, [1.]),
                              "rays": [[zos.operand(op, first, second, args) for op in COLUMNS] for args in RAYS]})
            data.update(wave=wave, indices=indices, candidates=surfaces, ray_inputs=RAYS, columns=COLUMNS, pairs=pairs)
            if name == "sequential":
                data["sampled_image"] = _sampled_image(zos, wave, image)
            data["image_shift"] = _image_shift(zos, image, wave, pairs)
            data["make_double_pass"] = {str(first): _single(zos, path, first, wave) for first in surfaces}
            if name == "reflective":
                data["mirror_diagnostics"] = _mirror_diagnostics(zos)
        _save(dest / f"ghost_{name}.json", data)
        print(f"[ghost {name}] recorded", flush=True)
