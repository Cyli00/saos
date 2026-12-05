"""以 sequential 双胶合为基础，录制系统设置对首面、光阑和像面光线的影响。"""

import json
import tempfile
from datetime import date
from itertools import product
from pathlib import Path

import case_variants
from rtc import zmx
from saos import prescription

OUTPUT = Path(__file__).parent / "fixtures" / "rtc" / "modes"
FIELDS = [(0, 0), (0, 1), (0.5, 0), (0.26, 0.72), (-0.2, 0.45)]
PUPIL = [(0, 0), (0, 1), (0.31, -0.47), (-0.6, 0.72)]


def variants():
    for aperture, field, aiming in product(("entrance_pupil_diameter", "object_na", "float_by_stop"),
                                          ("angle", "object_height"), ("off", "paraxial", "real")):
        yield f"{aperture}-{field}-{aiming}", aperture, field, aiming


def settings(aperture, field, aiming):
    p = case_variants.base("sequential")
    p["object"]["thickness"] = 85
    p["fields"] = {"type": field, "x": [0, 2, 0], "y": [0, 0, 4], "normalization": "rectangular"}
    p["aperture"] = {"type": aperture}
    if aperture != "float_by_stop":
        p["aperture"]["value"] = 0.05 if aperture == "object_na" else 8
    del p["surfaces"][0]["stop"], p["surfaces"][-1]["solves"]
    p["surfaces"][-1]["thickness"] = 3
    p["surfaces"].append({"radius": "inf", "thickness": 95, "stop": True, "semi_diameter": 4})
    p["ray_aiming"] = aiming
    return p


def record(zos, names, ctx, trace_rows):
    cases = {name: settings(ap, ft, aim) for name, ap, ft, aim in variants()}
    p = settings("entrance_pupil_diameter", "angle", "off")
    p["fields"]["vignetting"] = {"vdx": [0.01, 0.12, -0.2]}
    cases["vignetting"] = p
    for field in ("paraxial_image_height", "real_image_height", "theodolite_angle"):
        for normalization in ("radial", "rectangular"):
            for distance in (85, "inf"):
                p = settings("entrance_pupil_diameter", field, "off")
                p["object"]["thickness"] = distance
                p["fields"]["normalization"] = normalization
                cases[f"{field}-{normalization}-{distance}"] = p
    for aperture, value in (("working_f_number", 8), ("object_cone_angle", 4)):
        p = settings(aperture, "object_height", "off")
        p["aperture"]["value"] = value
        cases[aperture] = p
    for kind in ("uniform", "gaussian", "cosine_cubed"):
        p = settings("entrance_pupil_diameter", "object_height", "off")
        p["apodization"] = {"type": kind, **({"factor": 0.7} if kind == "gaussian" else {})}
        cases[kind] = p
    for distance in (0, -30):
        for aperture in ("entrance_pupil_diameter", "object_na", "float_by_stop"):
            p = settings(aperture, "object_height", "off")
            p["object"]["thickness"] = distance
            cases[f"{aperture}-distance-{distance}"] = p
    for aperture, value in (("object_na", .05), ("working_f_number", 35), ("object_cone_angle", 4)):
        p = settings(aperture, "object_height", "off")
        p["telecentric_object"] = True
        p["aperture"]["value"] = value
        cases[f"tele-{aperture}"] = p
    for normalization in ("radial", "rectangular"):
        p = settings("entrance_pupil_diameter", "theodolite_angle", "off")
        p["fields"].update(x=[0., -6., 20.], y=[0., 10., 30.], normalization=normalization)
        cases[f"mixed-{normalization}"] = p
    missing = set(names) - cases.keys()
    if missing:
        raise ValueError(f"unknown modes variants: {sorted(missing)}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name in names or cases:
        zos.build(prescription.normalize(cases[name]))
        with tempfile.TemporaryDirectory() as folder:
            native = Path(folder) / "lens.zmx"
            zos.export_native(native)
            lens_text = zmx.decode_zmx_bytes(native.read_bytes())
        lens = zmx.parse_text(lens_text)
        rows = [(w, hx, hy, px, py) for w, (hx, hy), (px, py) in product(range(1, 4), FIELDS, PUPIL)]
        truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                 "rays": {s: trace_rows(ctx, rows, s) for s in (1, lens.stop_index, ctx.surface(-1))},
                 "operands": {op: ctx.op(op, 0, lens.primary_wave) for op in ("ENPP", "EPDI", "EXPP", "EXPD")}}
        with tempfile.NamedTemporaryFile("w", dir=OUTPUT, suffix=".tmp", encoding="utf-8", delete=False) as f:
            json.dump(truth, f, separators=(",", ":"), allow_nan=False)
        Path(f.name).replace(OUTPUT / f"{name}.json")
        print(f"[{name}] recorded", flush=True)
