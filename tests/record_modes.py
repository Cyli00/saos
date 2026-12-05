"""以 sequential 双胶合为基础，录制系统设置对首面、光阑和像面光线的影响。"""

import tempfile
from datetime import date
from itertools import product
from pathlib import Path

import case_variants
from record_rays import _save
from rtc import zmx
from saos import prescription

OUTPUT = Path(__file__).parent / "fixtures" / "rtc" / "modes"
FIELDS = [(0, 0), (0, 1), (0.5, 0), (0.26, 0.72), (-0.2, 0.45)]
PUPIL = [(0, 0), (0, 1), (0.31, -0.47), (-0.6, 0.72)]


RAYS = [(2, hx, hy, px, py) for hx, hy in [(0., 0.), (0., 1.), (.2, .7)]
        for px, py in [(0., 0.), (0., .5), (.4, -.3), (1., 0.), (0., 1.)]]
SETTINGS = {"StandardSpot": {"Wavelength": 2, "Pattern": "Square", "RayDensity": 7, "ReferTo": "Centroid"},
            "GeometricEncircledEnergy": {"Wavelength": 2, "ShowDiffractionLimit": False, "SampleSize": "S_32x32", "RadiusMaximum": 4000},
            "GeometricMtf": {"Wavelength": 2, "MultiplyByDiffractionLimit": False, "SampleSize": "S_32x32", "MaximumFrequency": 5},
            "RayFan": {"Wavelength": 2, "Field": 3, "NumberOfRays": 5}}


def samples(analyses):
    out = {"spot_rms_um": [row[0] for row in analyses["StandardSpot"]["spot"]["rms_radius"]]}
    for name, indices in (("GeometricEncircledEnergy", [2, 120, 173, 215, 310, 360]), ("GeometricMtf", [0, 10, 86, 140, 298])):
        chart = analyses[name]["series"][2]
        out[name] = {"x": [chart["x"][i] for i in indices],
                     "y": {k: [series[i] for i in indices] for k, series in chart["y"].items()}}
    out["fan"] = [s["y"] for s in analyses["RayFan"]["series"]]
    return out


def record_apodization(zos, image, text_path):
    analyses = {name: zos.analysis(name, opts, text_path) for name, opts in SETTINGS.items()}
    ops = {op: zos.operand(op, i, 2, args) for op, i, args in
           (("RELI", 10, [3, 0]), ("GMTA", 1, [3, .15, 1, 1]), ("GENC", 1, [3, .8, 1, 0, 1]),
            ("RSCE", 3, [0, 1]), ("CENY", image, [3, 0, 10]))}
    return {"batch": [list(ray) + [float(w)] for ray, w in zip(RAYS, zos.trace_batch(RAYS, image).intensity, strict=True)],
            "operands": ops, **samples(analyses)}


AFOCAL_ANALYSES = {"RayFan": {"NumberOfRays": 4}, "OpticalPathFan": {"NumberOfRays": 4},
                   "StandardSpot": {"RayDensity": 3}, "FftMtf": {"SampleSize": "S_32x32"}}


def afocal_samples(analyses):
    spot = analyses["StandardSpot"]["spot"]
    mtf = analyses["FftMtf"]["series"][0]
    return {"fans": {k: [next(iter(curve["y"].values())) for curve in analyses[k]["series"]] for k in ("RayFan", "OpticalPathFan")},
            "spot": [spot[k][2][0] for k in ("rms_radius", "geo_radius")],
            "mtf": {"x_label": mtf["x_label"], "x": mtf["x"][::30], "y": {k: v[::30] for k, v in mtf["y"].items()}}}


def afocal_geometry(analyses):
    return {name: {"x": result["series"][0]["x"], "y": result["series"][0]["y"]} for name, result in analyses.items()}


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


DIRECT_FIELDS = [(0, 0), (0, 1), (1, 0), (.26, .72), (-.6, .37), (.17, -.93)]
DIRECT_PUPIL = [(0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (.001, .003), (.18, .47), (-.63, .35), (.58, -.74), (-.55, -.81)]


def plane_stops():
    for case in ("sequential", "iris", "reflective"):
        for distance in (("inf", 85) if case == "sequential" else ("inf",)):
            apertures = ("epd", "floa", "obna") if distance == 85 else ("epd", "floa")
            for aperture, field, aim in product(apertures, ("angle", "object_height") if distance == 85 else ("angle",),
                                                ("paraxial", "real") if distance == 85 else ("paraxial",)):
                p = case_variants.base(case)
                p["object"]["thickness"] = distance
                for surface in p["surfaces"]:
                    for key in ("stop", "aperture", "solves"):
                        surface.pop(key, None)
                height = {"sequential": 5, "iris": 10, "reflective": .2}[case]
                radius = {"sequential": 4, "iris": 2.5, "reflective": 35}[case]
                p["fields"] = {"type": field, "x": [0, .4*height, 0], "y": [0, 0, height], "normalization": "rectangular"}
                p["aperture"] = {"type": {"epd": "entrance_pupil_diameter", "floa": "float_by_stop", "obna": "object_na"}[aperture]}
                if aperture != "floa":
                    p["aperture"]["value"] = 2*radius if aperture == "epd" else .05
                p["ray_aiming"], p["ray_aiming_options"] = aim, {"cache": False}
                p["surfaces"].insert(0, {"radius": "inf", "thickness": 2, "stop": True, "semi_diameter": radius})
                yield f"direct-{case}-{aperture}-{distance}-{field}-{aim}", p


VIGNETTE_FIELDS = [(0., 0.), (1., 0.), (0., 1.), (.625, .75), (.75, .875), (.5, 0.), (0., .5), (.75, .75),
                   (.5625, .75), (.5, .5), (.49, .5), (.51, .5), (.5, .49), (.5, .51), (-.25, .875), (1., 1.)]


def unequal_field_tables():
    sites = {"O": (0., 0.), "X": (8., 0.), "Y": (0., 2.)}
    factors = {"O": (.08, -.03, .12, .18, 13.), "X": (-.12, .14, .24, -.07, -23.), "Y": (.21, .11, -.14, .31, 37.)}
    for field, norm in product(("angle", "object_height", "paraxial_image_height", "theodolite_angle"), ("rectangular", "radial")):
        for order in (("OXY", "OYX", "XYO") if field == "angle" and norm == "rectangular" else ("OYX",)):
            p = settings("entrance_pupil_diameter", field, "off")
            p["fields"].update(x=[sites[k][0] for k in order], y=[sites[k][1] for k in order], normalization=norm,
                               vignetting={k: [factors[j][i] for j in order] for i, k in enumerate(("vdx", "vdy", "vcx", "vcy", "van"))})
            yield f"vignette-{field}-{norm}-{order}", p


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
    for kind in ("uniform", "cosine_cubed"):
        p = settings("entrance_pupil_diameter", "angle", "off")
        p["object"]["thickness"] = "inf"
        p["apodization"] = {"type": kind}
        cases[f"cosinf-{kind}"] = p
    for kind in ("uniform", "gaussian", "cosine_cubed"):
        p = settings("entrance_pupil_diameter", "object_height", "off")
        p["apodization"] = {"type": kind, **({"factor": 0.7} if kind == "gaussian" else {})}
        cases[kind] = p
    p = settings("object_cone_angle", "object_height", "off")
    p["aperture"]["value"] = 10
    p["apodization"] = {"type": "cosine_cubed"}
    cases["cosine-cone"] = p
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
    for base, radius, site, shift in product(("iris", "sequential"), (1.3, 3.2), ("front", "middle", "back"), (None, .37)):
        p = case_variants.base("iris") if base == "iris" else settings("float_by_stop", "object_height", "paraxial")
        p["fields"] = {"type": "angle", "y": [0, 3.7]} if base == "iris" else {"type": "object_height", "y": [0, 6.4]}
        for row in p["surfaces"]:
            row.pop("stop", None)
            row.pop("aperture", None)
        stop = {"front": 1, "middle": 3, "back": 6 if base == "iris" else 4}[site]
        p["surfaces"][stop-1].update(stop=True, semi_diameter=radius)
        p["ray_aiming"] = "real"
        p["ray_aiming_options"] = {"cache": True} if shift is None else {"pupil_shift": [0, 0, shift], "cache": False}
        cases[f"pupil-{base}-{radius}-{site}-{shift}"] = p
    for unit in prescription.AFOCAL_UNITS:
        p = settings("entrance_pupil_diameter", "angle", "off")
        p["afocal"] = {"units": unit}
        cases[f"afocal-{unit}"] = p
    for tele, angle, stop in product((False, True), (.25, 1, 4, 8, 12), (1, 2, 4)):
        p = settings("object_cone_angle", "object_height", "off")
        p["telecentric_object"] = tele
        p["aperture"]["value"] = angle
        p["surfaces"][-1].pop("stop")
        p["surfaces"][stop-1]["stop"] = True
        cases[f"pupil-cone-{int(tele)}-{angle}-{stop}"] = p
    cases.update(plane_stops())
    cases.update(unequal_field_tables())
    for field, distance in [*((field, "inf") for field in ("paraxial_image_height", "real_image_height", "theodolite_angle")),
                            *product(("angle", "object_height"), (85, 0, -30))]:
        p = settings("entrance_pupil_diameter", field, "off")
        p["object"]["thickness"] = distance
        cases[f"opd-{field}-{distance}"] = p
    p = settings("entrance_pupil_diameter", "angle", "off")
    p["afocal"] = {"units": "radians"}
    cases["opd-afocal-sequential"] = p
    p = case_variants.base("sequential")
    p["afocal"] = {"units": "radians"}
    p["aperture"]["value"] = 6
    p["fields"] = {"type": "angle", "x": [0, .3, .45], "y": [0, 0, .75], "normalization": "rectangular"}
    p["surfaces"][-1].pop("solves")
    p["surfaces"][-1]["thickness"] = 121.88342755725476
    p["surfaces"].extend([{"radius": 32.5, "thickness": .5, "material": "N-SF5"},
                          {"radius": 11., "thickness": 1., "material": "N-BK7"}, {"radius": -15.375, "thickness": 12}])
    cases["opd-afocal-telescope"] = p
    for name, unit in product(("sequential", "telescope"), ("radians", "degrees", "off")):
        p = dict(cases[f"opd-afocal-{name}"])
        if unit == "off":
            p.pop("afocal")
        else:
            p["afocal"] = {"units": unit}
        cases[f"ray-units-{name}-{unit}"] = p
    for radius, distance in product((-25, 25), (-.03, 0, .03)):
        p = settings("entrance_pupil_diameter", "object_height", "off")
        p["surfaces"][0]["radius"], p["object"]["thickness"] = radius, distance
        cases[f"opd-cross-{radius}-{distance}"] = p
    for mode, distance, aim in product(("OP2", "OP4", "WFNO"), (85, "inf"), ("paraxial", "real")):
        field = {"OP2": "paraxial_image_height", "OP4": "theodolite_angle", "WFNO": "angle"}[mode]
        p = settings("working_f_number" if mode == "WFNO" else "entrance_pupil_diameter", field, aim)
        p["object"]["thickness"] = distance
        p["aperture"]["value"] = 35 if mode == "WFNO" else 8
        p["fields"].update(x=[0, .9, 2], y=[0, 1, 4])
        p["ray_aiming_options"] = {"cache": False}
        p["surfaces"][-1].pop("stop")
        p["surfaces"].insert(0, {"radius": "inf", "thickness": 1, "stop": True, "semi_diameter": 4})
        cases[f"direct-{mode}-{distance}-{aim}"] = p
    for radius, semi in ((10, 5), (-10, 7)):
        p = case_variants.base("sequential")
        surfaces = p["surfaces"]
        surfaces[0].update(radius=radius)
        surfaces[0].pop("stop")
        surfaces[1].update(radius=-radius)
        surfaces[-1].pop("solves")
        surfaces[-1]["thickness"] = 2
        surfaces.append({"radius": "inf", "thickness": 50, "stop": True, "semi_diameter": semi})
        p["aperture"] = {"type": "float_by_stop"}
        cases[f"calibration-power-{radius}-{semi}"] = p
    p = case_variants.base("iris")
    p["surfaces"].insert(5, {"type": "CoordinateBreak", "thickness": 1.5, "params": {"par2": .3, "par3": 17}})
    cases["calibration-iris-tilt-consider"] = p
    missing = set(names) - cases.keys()
    if missing:
        raise ValueError(f"unknown modes variants: {sorted(missing)}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name in names or cases:
        zos.build(prescription.normalize(cases[name]))
        if name == "calibration-iris-tilt-consider":
            zos.system.SystemData.Advanced.ParaxialRays = zos.zosapi().SystemData.ParaxialRaysSetting.ConsiderCoordinateBreaks
        with tempfile.TemporaryDirectory() as folder:
            native = Path(folder) / "lens.zmx"
            zos.export_native(native)
            lens_text = zmx.decode_zmx_bytes(native.read_bytes())
        lens = zmx.parse_text(lens_text)
        if name.startswith("cosinf-"):
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text}
        elif name.startswith("ray-units-"):
            fields = ((.26, .72), (-.54, .37))
            pupils = ((.4, -.3), (-.6, .72), (0., 0.))
            rows = [(w, *f, *p) for w, f, p in product(range(1, 4), fields, pupils)]
            names_ray = ("TRAX", "TRAY", "TRAR", "ANAX", "ANAY", "ANAR")
            names_rms = ("RSCE", "RSCH", "RSRE", "RSRH")
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "columns": names_ray, "operands": [[w, *q, *[ctx.op(op, 0, w, *q) for op in names_ray]] for w, *q in rows],
                     "rms4_columns": names_rms, "rms4": [[w, *f, *[ctx.op(op, 3, w, *f) for op in names_rms]]
                                                          for w, f in product(range(4), fields)]}
        elif name.startswith("opd-"):
            fields = ((0, 0), (0, 1), (.5, 0), (.35, -.62))
            pupils = ((0, 0), (0, 1), (1, 0), (.5, -.25), (-.6, .72), (0, -.85), (-.55, -.45))
            rows = [(w, *f, *p) for w, f, p in product(range(1, 4), fields, pupils)]
            with tempfile.TemporaryDirectory() as folder:
                fans = {w: zos.analysis("OpticalPathFan", {"Wavelength": w, "Field": 3, "NumberOfRays": 5},
                                        Path(folder) / f"fan-{w}.txt")["series"] for w in range(0 if lens.afocal_unit else 1, 4)}
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "opdc": [[*r, ctx.op("OPDC", 0, *r)] for r in rows],
                     "valid": [row[5] == 0 for row in trace_rows(ctx, rows, ctx.surface(-1))],
                     "fan": {w: ([v["y"] for v in curves] if w == 0 else [next(iter(v["y"].values())) for v in curves])
                             for w, curves in fans.items()}}
        elif name.startswith("pupil-"):
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "operands": {op: ctx.op(op, 0, lens.primary_wave) for op in ("EXPP", "EXPD")}}
        elif name.startswith("vignette-"):
            scale_y = .25 if lens.field_normalization == "radial" else 1.
            rows = [(lens.primary_wave, x, y * scale_y, *pupil) for x, y in VIGNETTE_FIELDS
                    for pupil in ((0., 0.), (.5, -.25), (-.25, .75))]
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "rays": {s: trace_rows(ctx, rows, s) for s in (1, lens.stop_index, ctx.surface(-1))}}
        elif name.startswith("calibration-"):
            rows = [(lens.primary_wave, 0, 0, 0, py) for py in (0, .05, .25, .5, .75, 1)]
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "rays": {s: trace_rows(ctx, rows, s) for s in (1, lens.stop_index, ctx.surface(-1))},
                     "operands": {op: ctx.op(op, 0, lens.primary_wave) for op in ("ENPP", "EPDI")}}
        elif name.startswith("direct-"):
            rows = [(w, *field, *pupil) for w, field, pupil in product(range(1, 4), DIRECT_FIELDS, DIRECT_PUPIL)]
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "rays": {s: trace_rows(ctx, rows, s) for s in (1, ctx.surface(-1))}}
            if lens.field_type in ("OP2", "OP4") or lens.aperture_type == "WFNO":
                truth["operands"] = {op: ctx.op(op, 0, lens.primary_wave) for op in ("EXPP", "EXPD", "ENPP", "EPDI")}
        else:
            rows = [(w, hx, hy, px, py) for w, (hx, hy), (px, py) in product(range(1, 4), FIELDS, PUPIL)]
            truth = {"source": f"OpticStudio 24.1 ZOS-API, {date.today()}", "zmx": lens_text,
                     "rays": {s: trace_rows(ctx, rows, s) for s in (1, lens.stop_index, ctx.surface(-1))},
                     "operands": {op: ctx.op(op, 0, lens.primary_wave) for op in ("ENPP", "EPDI", "EXPP", "EXPD")}}
        if name.startswith("afocal-"):
            with tempfile.TemporaryDirectory() as folder:
                analyses = {k: zos.analysis(k, {"Field": 3, "Wavelength": 2, **v}, Path(folder) / f"{k}.txt") for k, v in AFOCAL_ANALYSES.items()}
            truth["afocal"] = afocal_samples(analyses)
            if cases[name]["afocal"]["units"] in ("radians", "degrees", "arcminutes"):
                opts = {"GeometricMtf": {"MultiplyByDiffractionLimit": False}, "GeometricEncircledEnergy": {"ShowDiffractionLimit": False}}
                with tempfile.TemporaryDirectory() as folder:
                    truth["afocal"]["geometry"] = afocal_geometry({k: zos.analysis(k, {"Field": 3, "Wavelength": 2, "SampleSize": "S_32x32", **v},
                                                                                 Path(folder) / f"{k}.txt") for k, v in opts.items()})
        if name.startswith("cosinf-") or name in ("uniform", "gaussian", "cosine_cubed", "cosine-cone"):
            with tempfile.TemporaryDirectory() as folder:
                truth["photometry"] = record_apodization(zos, ctx.surface(-1), Path(folder) / "analysis.txt")
        _save(OUTPUT / f"{name}.json", truth)
        print(f"[{name}] recorded", flush=True)
