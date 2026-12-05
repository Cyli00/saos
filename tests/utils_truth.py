"""以 OpticStudio 24.1 公开编辑器工具录制前后原生处方和像面实光线。"""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path

from rtc import zmx

ROOT = Path(__file__).parent / "fixtures"
TARGET = ROOT / "rtc" / "utils"
BASES = ("sequential", "iris", "reflective", "folded", "mixed", "non_sequential")
APERTURES = {
    "circular": "ConvertSemiDiametersToCircularApertures",
    "floating": "ConvertSemiDiametersToFloatingApertures",
    "maximum": "ConvertSemiDiametersToMaximumApertures",
    "remove": "RemoveAllApertures",
    "replace_vignetting": "ReplaceVignettingWithApertures",
}
SURFACES = {"sequential": (1, 3), "iris": (3, 5), "reflective": (2, 4), "folded": (5, 6), "mixed": (1, 2)}


def _native(zos, directory):
    path = directory / "after.zmx"
    zos.export_native(path)
    return zmx.decode_zmx_bytes(path.read_bytes())


def _rays(zos, lens, *, extra=False):
    fields = [(0.0, 0.0), (0.25, 0.65)]
    rows = [(w, hx, hy, px, py) for w in sorted({lens.primary_wave, 1})
            for hx, hy in fields for px, py in ((0., 0.), (0.24, -0.42), (-0.77, 0.19))]
    if extra:
        rows.extend([(1, .4, -.5, -.18, .12), (1, 0., 1., .58, .46), (1, 0., 1., -.72, -.32),
                     (1, .65, .35, .12, -.68), (1, 0., 0., .95, 0.), (1, 0., 0., 0., -.94)])
    result = zos.trace_batch(rows, int(zos.system.LDE.NumberOfSurfaces) - 1)
    columns = [getattr(result, k) for k in ("error", "vignette", "x", "y", "z", "l", "m", "n")]
    return [[*r, *[float(v) if math.isfinite(v) else None for v in values]]
            for r, values in zip(rows, zip(*columns), strict=True)]


def _system_tool(tool):
    if tool is None:
        return "unavailable"
    status = str(tool.RunAndWaitWithTimeout(30))
    if tool.IsRunning:
        tool.Cancel()
        raise TimeoutError(f"{status}: {tool.Status}")
    return str(tool.ErrorMessage) if not tool.Succeeded else ""


def _apply(zos, name, args):
    editor = zos.system.LDE
    lde = zos.zosapi().Editors.LDE
    if name in APERTURES:
        getattr(editor, "RunTool_" + APERTURES[name])()
        return ""
    if name in ("scale", "focus", "adjust"):
        tool = getattr(zos.system.Tools, {"scale": "OpenScale", "focus": "OpenQuickFocus", "adjust": "OpenQuickAdjust"}[name])()
        if tool is None:
            return "unavailable"
        try:
            general = zos.zosapi().Tools.General
            if name == "scale":
                tool.ScaleByFactor = True
                tool.ScaleFactor = args["factor"]
            elif name == "focus":
                tool.Criterion = getattr(general.QuickFocusCriterion, args["criterion"])
                tool.UseCentroid = args["centroid"]
            else:
                tool.Criterion = getattr(general.QuickAdjustCriterion, args["criterion"])
                tool.SurfaceParameter = getattr(general.QuickAdjustType, args["parameter"])
                tool.AdjustSurface = args["surface"]
                if "evaluate_surface" in args:
                    tool.EvaluateSurface = args["evaluate_surface"]
                else:
                    tool.SetEvaluateSurfaceImage()
            return _system_tool(tool)
        finally:
            tool.Close()
    if name == "reverse":
        msg = editor.RunTool_ReverseElements(args["first"], args["last"])
    elif name == "make_focal":
        msg = editor.RunTool_MakeFocal(args["focal_length"])
    elif name == "double_pass":
        msg = editor.RunTool_MakeDoublePass(args["surface"])
    elif name == "fold":
        msg = editor.RunTool_AddFoldMirror(args["surface"], getattr(lde.TiltType, args["axis"]), args["angle"])
    elif name == "tilt_decenter":
        settings = editor.GetTool_TiltDecenterElements()
        for key, value in args.items():
            setattr(settings, key, value)
        msg = editor.RunTool_TiltDecenterElements(settings)
    elif name == "local_to_global":
        return str(editor.RunTool_ConvertLocalToGlobalCoordinates(args["first"], args["last"], args["reference"]))
    elif name == "global_to_local":
        return str(editor.RunTool_ConvertGlobalToLocalCoordinates(args["first"], args["last"], getattr(lde.ConversionOrder, args["order"])))
    else:
        raise ValueError(name)
    return str(msg.Text) if msg else ""


def _plans(zos, base, group):
    first, last = SURFACES[base]
    image = int(zos.system.LDE.NumberOfSurfaces) - 1
    if group == "quick":
        focus = [(f"focus_{c}_{r}", "focus", {"criterion": c, "centroid": r == "centroid"})
                 for c in ("SpotSizeRadial", "SpotSizeXOnly", "SpotSizeYOnly", "RMSWavefront") for r in ("centroid", "chief")]
        adjust = [(f"adjust_{param}_{c}", "adjust", {"criterion": c, "parameter": param, "surface": (5 if base == "folded" else 1) if param == "Radius" else image - 1})
                  for c in ("SpotSizeRadial", "SpotSizeXOnly", "SpotSizeYOnly", "AngularRadial", "AngularXOnly", "AngularYOnly") for param in ("Radius", "Thickness")]
        return focus + adjust
    plans = [(name, name, {}) for name in APERTURES]
    focal = zos.operand("EFFL", 0, 0, [])
    if math.isfinite(focal) and abs(focal) > 1e-8:
        plans.append(("make_focal", "make_focal", {"focal_length": focal * 1.25}))
    plans.extend([
        ("scale", "scale", {"factor": 1.25}),
        ("reverse", "reverse", {"first": first, "last": last}),
        ("double_pass", "double_pass", {"surface": last}),
        ("tilt_decenter", "tilt_decenter", {"FirstSurface": first, "LastSurface": last, "DecenterX": 0.3, "DecenterY": -0.15,
                                          "TiltX": 2., "TiltY": -1.5, "TiltZ": 0.75}),
        ("local_to_global", "local_to_global", {"first": first, "last": last, "reference": first}),
        ("global_to_local", "global_to_local", {"first": first, "last": last, "order": "Forward"}),
        ("global_to_local_reverse", "global_to_local", {"first": first, "last": last, "order": "Reverse"}),
    ])
    if base in ("iris", "folded"):
        plans.append(("fold", "fold", {"surface": 6 if base == "iris" else 1, "axis": "XTilt", "angle": 64.}))
    return plans


VARIANTS = {
    "sequential": ("axial", "axial_asphere", "binary_pickup", "coated_binary_pickup", "multi", "afocal", "pivot"),
    "iris": ("vignetted", "vignetted_clear", "multi_aperture"),
    "mixed": ("tilt_offsets",),
    "folded": ("convert", "global_breaks", "fold_stop", "fold_stop_off_axis"),
}


def _variant(zos, base, label):
    from case_variants import HANDWRITTEN_VIGNETTING
    from saos import prescription

    raw = json.loads((ROOT / "cases" / f"{base}.json").read_text(encoding="utf-8"))
    if label == "tilt_offsets":
        return [(name, "tilt_decenter", {"FirstSurface": 1, "LastSurface": 2, "DecenterX": dx, "DecenterY": dy,
                                         "TiltX": tx, "TiltY": ty, "TiltZ": tz})
                for name, dx, dy, tx, ty, tz in (("negative", -.9, .45, -5., 3., -.75),
                                                   ("large", 1.8, -1.2, 8., -6., 1.5))]
    if label == "global_breaks":
        msg = _apply(zos, "local_to_global", {"first": 1, "last": 6, "reference": 1})
        if msg != "Success":
            raise RuntimeError(msg)
        return [(order, "global_to_local", {"first": 1, "last": 10, "order": order}) for order in ("Forward", "Reverse")]
    if label == "pivot":
        return [(str(global_coordinates), "tilt_decenter",
                 {"FirstSurface": 2, "LastSurface": 3, "DecenterX": .2, "DecenterY": -.1, "TiltX": 2.,
                  "TiltY": -3., "TiltZ": .5, "PivotX": .55, "PivotY": -.25, "PivotZ": 1.3,
                  "GlobalCoordinates": global_coordinates}) for global_coordinates in (False, True)]
    if label.startswith("fold_stop"):
        if label == "fold_stop_off_axis":
            raw["fields"]["x"] = raw["fields"]["x"][1:]
            raw["fields"]["y"] = raw["fields"]["y"][1:]
        plans = [(f"{axis}_{angle}", "fold", {"surface": 1, "axis": axis, "angle": angle})
                 for axis, angle in (("XTilt", -35.), ("YTilt", 64.), ("YTilt", -35.), ("XTilt", 64.))]
    elif label.startswith("axial"):
        raw["wavelengths"] = {"um": [0.5876]}
        raw["fields"] = {"type": "angle", "y": [0.]}
        raw["surfaces"][-1].pop("solves")
        if label == "axial_asphere":
            raw["surfaces"][0].update(type="EvenAspheric", params={"par2": 2e-6, "par3": -8e-9})
        plans = [(key, op, args) for key, op, args in _plans(zos, base, "quick") if op == "focus"]
        plans.append(("adjust_at_glass", "adjust", {"parameter": "Radius", "surface": 1,
                                                     "evaluate_surface": 3, "criterion": "SpotSizeRadial"}))
    elif label == "afocal":
        raw["afocal"] = {"units": "milliradians"}
        raw["surfaces"][-1].pop("solves")
        plans = _plans(zos, base, "quick")
    elif label.startswith("vignetted"):
        raw["fields"]["vignetting"] = HANDWRITTEN_VIGNETTING
        if label == "vignetted_clear":
            for row in raw["surfaces"]:
                row.pop("aperture", None)
        plans = [(op, op, {}) for op in APERTURES]
    elif label in ("multi", "multi_aperture"):
        raw["configurations"] = [{"operand": "THIC", "params": [1], "values": [3., 7.]},
                                 {"operand": "APER", "params": [], "values": [6., 9.]}]
        plans = [(op, op, {}) for op in APERTURES] + [("scale", "scale", {"factor": 1.25})]
    elif label in ("binary_pickup", "coated_binary_pickup"):
        raw["surfaces"][0].update(type="Binary2", params={"par13": 2, "par14": 5., "par15": -80., "par16": 6.},
                                  aperture={"type": "elliptical", "x_half": 5.5, "y_half": 5., "x_decenter": .15})
        raw["surfaces"][1]["solves"] = {"thickness": {"type": "pickup", "surface": 1, "scale": .5, "offset": .2}}
        plans = [("reverse_pair", "reverse", {"first": 1, "last": 2}),
                 ("reverse_tail", "reverse", {"first": 2, "last": 3}), ("scale", "scale", {"factor": 1.25})]
        if label == "coated_binary_pickup":
            raw["surfaces"][0]["coating"] = "HEAR1"
            raw["surfaces"][2]["coating"] = "HEAR2"
            plans.append(("tilt", "tilt_decenter", {"FirstSurface": 1, "LastSurface": 2, "DecenterX": .12,
                                                   "DecenterY": -.07, "TiltX": .6, "TiltY": -.35, "TiltZ": .17}))
    else:
        plans = [("full_local_to_global", "local_to_global", {"first": 1, "last": 6, "reference": 1}),
                 ("full_global_to_local", "global_to_local", {"first": 1, "last": 6, "order": "Forward"}),
                 ("fold_y", "fold", {"surface": 1, "axis": "YTilt", "angle": -35.}),
                 ("pivot", "tilt_decenter", {"FirstSurface": 5, "LastSurface": 6, "DecenterX": .2, "DecenterY": -.1,
                                             "TiltX": 2., "TiltY": -3., "TiltZ": .5, "PivotX": .55,
                                             "PivotY": -.25, "PivotZ": 1.3, "GlobalCoordinates": True})]
    zos.build(prescription.normalize(raw))
    if label == "coated_binary_pickup":
        from polar_truth import _offsets
        _offsets(zos)
    return plans


def _record(zos, directory, base, path, key, plans):
    text = _native(zos, directory)
    lens = zmx.parse_text(text)
    data = {"source": "OpticStudio 24.1.0 public ZOS-API", "base": base, "mode": str(zos.system.Mode),
            "zmx_before": text, "experiments": {},
            "ray_columns": ["wave", "hx", "hy", "px", "py", "error", "vignette", "x", "y", "z", "l", "m", "n"]}
    for name, op, args in plans:
        zos.load(path)
        status = _apply(zos, op, args)
        result = {"operation": op, "params": args, "status": status}
        if status in ("", "Success"):
            if op in ("focus", "adjust"):
                surface = args.get("surface", int(zos.system.LDE.NumberOfSurfaces) - 2)
                param = args.get("parameter", "Thickness")
                value = float(getattr(zos.system.LDE.GetSurfaceAt(surface), param))
                result["result"] = value if math.isfinite(value) else None
                if not math.isfinite(value):
                    result["nonfinite"] = str(value)
            else:
                result["zmx_after"] = _native(zos, directory)
                result["rays"] = _rays(zos, lens, extra=key == "variant_mixed_tilt_offsets")
                if zos.system.MCE.NumberOfConfigurations > 1:
                    result["config_sds"] = {}
                    for config in range(1, int(zos.system.MCE.NumberOfConfigurations) + 1):
                        zos.select_configuration(config)
                        surfaces = range(int(zos.system.LDE.NumberOfSurfaces))
                        radii = [float(zos.system.LDE.GetSurfaceAt(i).SemiDiameter) for i in surfaces]
                        result["config_sds"][config] = [r if math.isfinite(r) else str(r) for r in radii]
        data["experiments"][name] = result
    if key in ("quick_iris", "quick_reflective"):
        from utils_focus_truth import afocal_spacing
        data["afocal_spacing"] = afocal_spacing(zos, base)
    output = directory / "result.json"
    output.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    output.replace(TARGET / f"{key}.json")
    print(f"[utils/{key}] {len(plans)} tools", flush=True)


def record(zos, names=()):
    import utils_report_truth

    TARGET.mkdir(parents=True, exist_ok=True)
    available = ("tools", "quick", "variants", "reports")
    selected = [x for x in names if x not in available]
    groups = [x for x in names if x in available] or list(available)
    for base in selected or BASES:
        if base not in BASES:
            raise ValueError(f"unknown utils case {base}")
        path = ROOT / "cases" / f"{base}.zmx"
        for group in groups:
            with tempfile.TemporaryDirectory(dir=TARGET) as temp:
                directory = Path(temp)
                if group == "reports":
                    utils_report_truth.record(zos, directory, base)
                elif group == "variants":
                    for label in VARIANTS.get(base, ()):
                        zos.load(path)
                        plans = _variant(zos, base, label)
                        variant = directory / "baseline.zmx"
                        zos.export_native(variant)
                        _record(zos, directory, base, variant, f"variant_{base}_{label}", plans)
                else:
                    zos.load(path)
                    plans = _plans(zos, base, group) if str(zos.system.Mode) == "Sequential" else []
                    _record(zos, directory, base, path, f"{group}_{base}", plans)
