from __future__ import annotations

import math
import re
import time
from typing import Any, Callable

from saos import geometry
from saos.protocol import ErrorCode, SaosError

VOLUME_MODELS = {"none": "None", "angle": "AngleScattering", "dll": "DLLDefinedScattering", "photoluminescence": "PhotoluminescenceModel"}
NSC_SETTINGS = {"max_intersections": "MaximumIntersectionsPerRay", "max_segments": "MaximumSegmentsPerRay",
                "max_nested": "MaximumNestedTouchingObjects", "min_relative_intensity": "MinimumRelativeRayIntensity",
                "min_absolute_intensity": "MinimumAbsoluteRayIntensity", "glue_distance": "GlueDistanceInLensUnits",
                "simple_ray_splitting": "SimpleRaySplitting"}
ZRD_FORMATS = ("UncompressedFullData", "CompressedBasicData", "CompressedFullData")
FACE_IS = {"default": "ObjectDefault", "reflective": "Reflective", "absorbing": "Absorbing"}
SCATTER_MODELS = {"none": "None", "lambertian": "Lambertian", "gaussian": "Gaussian", "abg": "ABg", "abg_file": "ABgFile",
                  "bsdf": "BSDF", "user": "User"}
SCATTER_ATTRS = {"fraction": "ScatterFraction", "sigma": "Sigma", "dll": "DLLName", "file": "FileName"}
SCATTER_NAME_ATTRS = {"abg": ("ReflectName", "TransmitName", "GetAvailableABgNames"),
                      "abg_file": ("ReflectFile", "TransmitFile", "GetAvailableFiles"),
                      "bsdf": ("ReflectFile", "TransmitFile", "GetAvailableFileNames")}
SCATTER_LISTS = {"dll": "GetAvailableDLLNames", "file": "GetAvailableFileNames"}
PL_ATTRS = {"absorption": ("AbsorptionFile", "GetAvailableAbsorptionFiles"), "emission": ("EmissionFile", "GetAvailableEmissionFiles"),
            "excitation": ("ExcitationFile", "GetAvailableExcitationFiles"), "quantum_yield": ("QuantumYield", "GetAvailableQuantumYieldFiles"),
            "efficiency": ("EfficiencySpectrum", None), "pl_density": ("PLDensity", None), "extinction_coefficient": ("ExtinctionCoefficient", None),
            "extinction_wavelength": ("ExtinctionWavelength", None), "threshold": ("Threshold", None), "basic_algorithm": ("BasicAlgorithm", None),
            "consider_mie": ("ConsiderMieScattering", None), "particle_index": ("ParticleIndex", None), "particle_density": ("ParticleDensity", None),
            "particle_radius": ("ParticleRadius", None), "use_mie_density": ("UseMieDensity", None), "mie_mean_path": ("MieMeanPath", None),
            "pl_mean_path": ("PLMeanPath", None)}
PL_EFFICIENCY = {"quantum_yield": "QuantumYield", "excitation": "Excitation"}
SOURCE_ATTRS = {"initial_phase": "InitialPhaseDeg", "coherence_length": "CoherenceLength", "reverse_rays": "ReverseRays",
                "pre_propagation": "PrePropagation"}
SOURCE_ENUMS = {"sampling": ("SamplingMethod", {"random": "Random", "sobol": "Sobol"}),
                "bulk_scatter": ("BulkScatter", {"many": "Many", "once": "Once", "never": "Never"})}
ARRAY_TYPES = {"none": "None", "rectangular": "Rectangular", "circular": "Circular", "hexapolar": "Hexapolar", "hexagonal": "Hexagonal"}
ARRAY_ATTRS = {"number_x": "ArrayNumberX", "number_y": "ArrayNumberY", "spacing_x": "ArraySpacingX", "spacing_y": "ArraySpacingY",
               "number": "ArrayNumber", "radius": "ArrayRadius", "rings": "ArrayRings", "spacing": "ArraySpacing"}
COLOR_MODES = {"system_wavelengths": "SystemWavelengths", "uniform": "UniformPowerSpectrum", "blackbody": "BlackBodySpectrum",
               "color_temperature": "ColorTemperature", "d65": "D65White", "spectrum_file": "SpectrumFile", "cie1931_xyz": "CIE1931Tristimulus",
               "cie1931_xy": "CIE1931Chromaticity", "cie1931_rgb": "CIE1931RGB", "cie1976": "CIE1976"}
COLOR_ATTRS = {"temperature": "TemperatureK", "from": "WavelengthFrom", "to": "WavelengthTo", "count": "SpectrumCount", "file": "SpectrumFile",
               "x": "X", "y": "Y", "z": "Z", "cx": "cx", "cy": "cy", "r": "R", "g": "G", "b": "B", "u": "u", "v": "v"}
TYPE_ATTRS = {"rays_ignore": "RaysIgnoreObject", "consider": "ConsiderObjects", "ignore": "IgnoreObjects", "is_detector": "ObjectIsADetector",
              "pixel_interpolation": "UsePixelInterpolation", "global_xyz_rotation": "UseGlobalXYZRotationOrder",
              "consider_ignore_when_splitting": "UseConsiderIgnoreWhenSplitting"}
RAYS_IGNORE = {"never": "Never", "always": "Always", "on_launch": "OnLaunch"}
DIFFRACTION_SPLIT = {"none": "DontSplitByOrder", "table": "SplitByTable", "dll": "SplitByDLL"}
INDEX_TYPES = {"isotropic": "Isotropic", "birefringent": "Birefringent", "grin": "GRIN"}
SOURCE_UNITS = {"watts": "Watts", "lumens": "Lumens", "joules": "Joules"}
ANALYSIS_UNITS = {"W/mm2": "WattsPerMMSq", "W/cm2": "WattsPerCMSq", "W/in2": "WattsPerinSq", "W/m2": "WattsPerMSq", "W/ft2": "WattsPerftSq"}
SAMPLING_HEADERS = ("# layout rays", "# analysis rays")
MODEL_RE = re.compile(r"^\s*(-?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)\s*,\s*(-?\d+(?:\.\d*)?(?:[eE][-+]?\d+)?)")


def is_nsc(system) -> bool:
    return str(system.Mode) == "NonSequential"


def kind_of(type_name: str) -> str:
    return "source" if type_name.startswith("Source") else "detector" if type_name.startswith("Detector") else "object"


def _cell(zosapi, obj, n: int):
    col = getattr(zosapi.Editors.NCE.ObjectColumn, f"Par{n}", None)
    if col is None:
        return None
    try:
        cell = obj.GetObjectCell(col)
    except Exception:  # noqa: BLE001 - 超出该类型的列
        return None
    header = str(cell.Header) if cell is not None and cell.Header is not None else ""
    return cell if header and header != "None" and "unused" not in header.lower() else None


def param_cells(zosapi, obj) -> dict[int, Any]:
    out = {}
    for n in range(1, 255):
        if getattr(zosapi.Editors.NCE.ObjectColumn, f"Par{n}", None) is None:
            break
        cell = _cell(zosapi, obj, n)
        if cell is not None:
            out[n] = cell
    return out


def param_cell(zosapi, obj, label: str, key: str, cells: dict[int, Any] | None = None):
    m = re.match(r"^par([1-9]\d{0,2})$", key, re.IGNORECASE)
    if m:
        cell = _cell(zosapi, obj, int(m.group(1)))
        if cell is not None:
            return cell
    for attempt in (cells, None):
        if attempt is None:
            cells = param_cells(zosapi, obj)
        if not m:
            for c in cells.values():
                if str(c.Header).strip().lower() == key.strip().lower():
                    return c
        if attempt is None:
            break
    raise SaosError(ErrorCode.BAD_ARGS, f"{label} ({obj.TypeName}) has no parameter {key!r}",
                    {"parameters": {f"par{n}": str(c.Header) for n, c in cells.items()}})


def volume_physics(obj) -> dict[str, Any] | None:
    vp = obj.VolumePhysicsData
    if not bool(vp.IsVolumePhysicsAvailable):
        return None
    model = str(vp.Model)
    out: dict[str, Any] = {"model": model}
    if model == "None":
        return out
    if model == "PhotoluminescenceModel":
        pl = vp.ModelSettings._S_PhotoluminescenceModel
        out["model"] = "photoluminescence"
        rev_eff = {v: k for k, v in PL_EFFICIENCY.items()}
        for key, (attr, _) in PL_ATTRS.items():
            v = getattr(pl, attr)
            out[key] = rev_eff.get(str(v), str(v)) if key == "efficiency" else (bool(v) if isinstance(v, bool) else
                                                                                 float(v) if isinstance(v, (int, float)) else str(v))
        return out
    impl = getattr(vp.ModelSettings, "__implementation__", vp.ModelSettings)
    if model == "DLLDefinedScattering":
        out["dll"] = str(impl.DLL)
        out["params"] = {str(impl.GetParameterName(i)): float(impl.GetParameterValue(i)) for i in range(int(impl.NumberOfParameters))}
    if model in ("DLLDefinedScattering", "AngleScattering"):
        out["mean_path"] = float(impl.MeanPath)
        if model == "AngleScattering" or bool(impl.AngleRequired):
            out["angle"] = float(impl.Angle)
    return out


def _scatter_settings(face):
    model = str(face.CurrentScatterModel)
    return model, getattr(face.CurrentScatterModelSettings, f"_S_{model}", None)


def read_face(face) -> dict[str, Any]:
    rev_is = {v: k for k, v in FACE_IS.items()}
    rev_model = {v: k for k, v in SCATTER_MODELS.items()}
    out: dict[str, Any] = {"face": int(face.FaceNumber), "name": str(face.FaceName), "is": rev_is.get(str(face.FaceIs), str(face.FaceIs))}
    coating = str(face.Coating)
    if coating and coating.upper() != "NONE":
        out["coating"] = coating
    if bool(face.IsProfile):
        out["profile"] = str(face.ProfileName)
    model, impl = _scatter_settings(face)
    key = rev_model.get(model, model)
    scatter: dict[str, Any] = {"model": key}
    if impl is not None and key != "none":
        if key in SCATTER_NAME_ATTRS:
            reflect, transmit, _ = SCATTER_NAME_ATTRS[key]
            for k, attr in (("reflect", reflect), ("transmit", transmit)):
                v = str(getattr(impl, attr, "") or "")
                if v and v.upper() != "NONE":
                    scatter[k] = v
        for k, attr in SCATTER_ATTRS.items():
            if hasattr(impl, attr):
                v = getattr(impl, attr)
                if k in ("dll", "file"):
                    if v:
                        scatter[k] = str(v)
                else:
                    scatter[k] = float(v)
        if key == "user":
            scatter["params"] = {str(impl.GetParameterName(i)): float(impl.GetParameterValue(i)) for i in range(int(impl.NumberOfParameters))}
        scatter["rays"] = int(face.NumberOfRays)
    out["scatter"] = scatter
    return out


def read_faces(obj) -> list[dict[str, Any]] | None:
    cs = obj.CoatScatterData
    if not bool(cs.IsCoatScatterAvailable):
        return None
    return [read_face(cs.GetFaceData(k)) for k in range(int(cs.NumberOfFaces))]


def read_scatter_to(obj) -> dict[str, Any] | None:
    st = obj.ScatterToData
    if not bool(st.IsScatterToAvailable):
        return None
    if str(st.ScatterToMethod) == "ImportanceSampling":
        rows = []
        for i in range(1, int(st.NumberOfRayData) + 1):
            r = st.GetRayData(i)
            if r is not None and int(r.Towards) > 0:
                rows.append({"row": i, "towards": int(r.Towards), "size": float(r.Size), "limit": float(r.Limit)})
        return {"importance": rows}
    listed = str(st.ScatterToList or "").strip()
    return {"objects": [int(x) for x in re.findall(r"\d+", listed)]} if listed else None


def _num(v: Any) -> Any:
    return bool(v) if isinstance(v, bool) else float(v) if isinstance(v, (int, float)) else str(v)


def read_source(obj) -> dict[str, Any] | None:
    sd = obj.SourcesData
    if not bool(sd.IsSourcesAvailable):
        return None
    out: dict[str, Any] = {"polarization": "random" if bool(sd.RandomPolarization) else
                           {"jx": float(sd.Jx), "jy": float(sd.Jy), "x_phase": float(sd.XPhase), "y_phase": float(sd.YPhase)}}
    out.update({k: _num(getattr(sd, a)) for k, a in SOURCE_ATTRS.items()})
    for key, (attr, names) in SOURCE_ENUMS.items():
        rev = {v: k for k, v in names.items()}
        out[key] = rev.get(str(getattr(sd, attr)), str(getattr(sd, attr)))
    array = {v: k for k, v in ARRAY_TYPES.items()}.get(str(sd.ArrayType), str(sd.ArrayType))
    if array != "none":
        out["array"] = {"type": array, **{k: _num(getattr(sd, a)) for k, a in ARRAY_ATTRS.items()}}
    mode = str(sd.SourceColor)
    color: dict[str, Any] = {"mode": {v: k for k, v in COLOR_MODES.items()}.get(mode, mode)}
    sub = getattr(sd.SourceColorSettings, f"_S_{mode}", None)
    if sub is not None:
        color.update({k: _num(getattr(sub, a)) for k, a in COLOR_ATTRS.items() if hasattr(sub, a)})
    out["color"] = color
    return out


def read_type_options(obj) -> dict[str, Any]:
    td = obj.TypeData
    out = {}
    for key, attr in TYPE_ATTRS.items():
        v = getattr(td, attr)
        if key == "rays_ignore":
            out[key] = {b: a for a, b in RAYS_IGNORE.items()}.get(str(v), str(v))
        elif key in ("consider", "ignore"):
            out[key] = [int(x) for x in re.findall(r"\d+", str(v or ""))]
        else:
            out[key] = bool(v)
    return out


def read_diffraction(obj) -> dict[str, Any] | None:
    dd = obj.DiffractionData
    if not bool(dd.IsDiffractionAvailable):
        return None
    split = {v: k for k, v in DIFFRACTION_SPLIT.items()}.get(str(dd.Split), str(dd.Split))
    out: dict[str, Any] = {"split": split, "start_order": int(dd.StartOrder), "stop_order": int(dd.StopOrder)}
    if split == "dll":
        out["dll"] = str(dd.DLL)
        n = int(dd.NumberOfParameters)
        out["reflect"] = {str(dd.GetReflectParameterName(i)): float(dd.GetReflectParameterValue(i)) for i in range(n)}
        out["transmit"] = {str(dd.GetTransmitParamaterName(i)): float(dd.GetTransmitParameterValue(i)) for i in range(n)}
    return out


def read_index(obj) -> dict[str, Any] | None:
    idx = obj.IndexData
    if not bool(idx.IsIndexAvailable):
        return None
    kind = {v: k for k, v in INDEX_TYPES.items()}.get(str(idx.IndexType), str(idx.IndexType))
    out: dict[str, Any] = {"type": kind}
    sub = getattr(idx.ModelSettings, f"_S_{INDEX_TYPES.get(kind, kind)}", None)
    if kind == "birefringent" and sub is not None:
        out.update(axis=[float(sub.Ax), float(sub.Ay), float(sub.Az)], mode=str(sub.Mode), reflections=str(sub.Reflections))
    elif kind == "grin" and sub is not None:
        out.update(dll=str(sub.DLL), max_step=float(sub.MaximumStepSize),
                   params={str(sub.GetParameterName(i)): float(sub.GetParameterValue(i)) for i in range(int(sub.NumberOfParameters))})
        if bool(sub.UsesFile):
            out["file"] = str(sub.File)
    return out


def type_files(obj) -> dict[str, str]:
    ts = obj.CurrentTypeSettings
    out = {}
    if ts is not None:
        for key, req, attr in (("file", "RequiresFile1", "FileName1"), ("file2", "RequiresFile2", "FileName2")):
            if bool(getattr(ts, req)):
                out[key] = str(getattr(ts, attr))
    return out


def indices(system, number: int, waves: int) -> list[float] | None:
    import System

    arr = System.Array.CreateInstance(System.Double, waves)
    try:
        if int(system.NCE.GetIndex(number, waves, arr)) == 0:
            return None
    except Exception:  # noqa: BLE001 - 光源、探测器没有材料
        return None
    return [float(v) for v in arr]


def matrix(system, number: int) -> tuple[list[float], list[float]] | None:
    m = system.NCE.GetMatrix(number, *([0.0] * 12))
    return ([float(v) for v in m[1:10]], [float(v) for v in m[10:13]]) if m[0] else None


def read_object(zosapi, system, number: int, waves: int) -> dict[str, Any]:
    o = system.NCE.GetObjectAt(number)
    type_name = str(o.Type)
    params = []
    for n, cell in param_cells(zosapi, o).items():
        kind = str(cell.DataType)
        value: Any = int(cell.IntegerValue) if kind == "Integer" else float(cell.DoubleValue) if kind == "Double" else str(cell.Value)
        params.append({"par": n, "name": str(cell.Header), "value": value})
    item: dict[str, Any] = {
        "index": number, "type": type_name, "type_label": str(o.TypeName), "kind": kind_of(type_name),
        "comment": str(o.Comment), "ref": int(o.RefObject), "inside_of": int(o.InsideOf),
        "position": [float(o.XPosition), float(o.YPosition), float(o.ZPosition)],
        "tilt": [float(o.TiltAboutX), float(o.TiltAboutY), float(o.TiltAboutZ)],
        "material": str(o.Material), "params": params,
    }
    item.update(type_files(o))
    if item["kind"] == "object":
        item["volume_physics"] = volume_physics(o)
        item["n"] = indices(system, number, waves)
    if item["kind"] != "source":
        item["faces"] = read_faces(o)
        scatter_to = read_scatter_to(o)
        if scatter_to:
            item["scatter_to"] = scatter_to
    else:
        item["source"] = read_source(o)
    item["type_options"] = read_type_options(o)
    for key, reader in (("diffraction", read_diffraction), ("index_model", read_index)):
        value = reader(o)
        if value and value.get("split", value.get("type")) not in ("none", "isotropic"):
            item[key] = value
    tf = matrix(system, number)
    item["global"] = {"rotation": tf[0], "offset": tf[1]} if tf else None
    return item


def is_group(row) -> bool:
    return str(row.Type) == "NonSequential"


def groups(system) -> list[int]:
    if is_nsc(system):
        return []
    lde = system.LDE
    return [i for i in range(int(lde.NumberOfSurfaces)) if is_group(lde.GetSurfaceAt(i))]


def select_group(system, group: int | None) -> None:
    if group is None or is_nsc(system):
        return
    if group not in groups(system):
        raise SaosError(ErrorCode.BAD_ARGS, f"surface {group} is not a NonSequential surface", {"groups": groups(system)})
    if int(system.NCE.ActiveSurface) != group:
        system.NCE.SetActiveSurface(group)


def objects(zosapi, system, group: int | None = None) -> list[dict[str, Any]]:
    select_group(system, group)
    waves = int(system.SystemData.Wavelengths.NumberOfWavelengths)
    return [read_object(zosapi, system, i, waves) for i in range(1, int(system.NCE.NumberOfObjects) + 1)]


def settings(system) -> dict[str, Any]:
    nd = system.SystemData.NonSequentialData
    return {k: (bool(getattr(nd, a)) if k == "simple_ray_splitting" else int(getattr(nd, a)) if k.startswith("max_") else float(getattr(nd, a)))
            for k, a in NSC_SETTINGS.items()}


def model_material(name: str) -> dict[str, float] | None:
    m = MODEL_RE.match(name or "")
    return {"nd": float(m.group(1)), "vd": float(m.group(2))} if m else None


def apply_settings(system, values: dict[str, Any]) -> None:
    nd = system.SystemData.NonSequentialData
    for key, value in values.items():
        attr = NSC_SETTINGS[key]
        setattr(nd, attr, value if key == "simple_ray_splitting" else (int(value) if key.startswith("max_") else float(value)))
        actual = getattr(nd, attr)
        if (bool(actual) != value) if key == "simple_ray_splitting" else not math.isclose(float(actual), float(value), rel_tol=1e-9, abs_tol=1e-15):
            raise SaosError(ErrorCode.BAD_ARGS, f"nsc.{key} did not take {value!r} (now {actual!r})")


def set_volume_physics(zosapi, obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import enum_member, pick_name

    vp = obj.VolumePhysicsData
    if not bool(vp.IsVolumePhysicsAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no volume physics")
    vp.Model = enum_member(type(vp.Model), "None", VOLUME_MODELS[spec["model"]], f"{label}.model")
    if spec["model"] == "none":
        return
    if spec["model"] == "photoluminescence":
        pl = vp.ModelSettings._S_PhotoluminescenceModel
        for key, (attr, lister) in PL_ATTRS.items():
            if key not in spec:
                continue
            value = spec[key]
            if lister:
                value = pick_name([str(n) for n in getattr(pl, lister)()], value, f"{label}.{key}")
            elif key == "efficiency":
                value = enum_member(type(pl.EfficiencySpectrum), "QuantumYield", PL_EFFICIENCY[value], f"{label}.{key}")
            setattr(pl, attr, value)
        check_back(label, {k: v for k, v in spec.items() if k != "model"}, volume_physics(obj))
        return
    impl = getattr(vp.ModelSettings, "__implementation__", vp.ModelSettings)
    if spec["model"] == "dll":
        impl.DLL = pick_name([str(d) for d in impl.GetAvailableDLLs()], spec["dll"], f"{label}.dll")
        names = [str(impl.GetParameterName(i)) for i in range(int(impl.NumberOfParameters))]
        for name, value in spec.get("params", {}).items():
            k = next((i for i, n in enumerate(names) if n.strip().lower() == name.strip().lower()), None)
            if k is None:
                raise SaosError(ErrorCode.BAD_ARGS, f"{label}.params: {impl.DLL} has no parameter {name!r}", {"parameters": names})
            impl.SetParameterValue(k, float(value))
            if not math.isclose(float(impl.GetParameterValue(k)), float(value), rel_tol=1e-12, abs_tol=1e-15):
                raise SaosError(ErrorCode.BAD_ARGS, f"{label}.params.{name} did not take {value!r}")
    impl.MeanPath = float(spec["mean_path"])
    if "angle" in spec:
        impl.Angle = float(spec["angle"])
    got = volume_physics(obj)
    if not math.isclose(got.get("mean_path", math.nan), float(spec["mean_path"]), rel_tol=1e-12):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}.mean_path did not take {spec['mean_path']!r} (now {got.get('mean_path')!r})")


def check_back(label: str, expect: Any, got: Any, path: str = "") -> None:
    problems: list[str] = []

    def walk(e: Any, g: Any, p: str) -> None:
        if isinstance(e, dict):
            for k, v in e.items():
                gv = g.get(k) if isinstance(g, dict) else None
                if gv is None and isinstance(g, dict):
                    gv = next((x for n, x in g.items() if str(n).strip().lower() == str(k).strip().lower()), None)
                walk(v, gv, f"{p}.{k}" if p else str(k))
        elif isinstance(e, list):
            if not isinstance(g, list) or len(g) != len(e):
                problems.append(p)
            else:
                for i, (a, b) in enumerate(zip(e, g)):
                    walk(a, b, f"{p}[{i}]")
        elif isinstance(e, bool) or e is None:
            if bool(g) != bool(e):
                problems.append(p)
        elif isinstance(e, (int, float)):
            if not isinstance(g, (int, float)) or not math.isclose(float(g), float(e), rel_tol=1e-9, abs_tol=1e-12):
                problems.append(p)
        elif str(g).strip().upper() != str(e).strip().upper():
            problems.append(p)

    walk(expect, got, path)
    if problems:
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: OpticStudio did not take {', '.join(problems)}", {"requested": expect, "actual": got})


def set_source(zosapi, obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member, pick_name

    sd = obj.SourcesData
    if not bool(sd.IsSourcesAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no Sources tab")
    with _named(label):
        pol = spec.get("polarization")
        if pol == "random":
            sd.RandomPolarization = True
        elif pol:
            sd.RandomPolarization = False
            for k, a in (("jx", "Jx"), ("jy", "Jy"), ("x_phase", "XPhase"), ("y_phase", "YPhase")):
                if k in pol:
                    setattr(sd, a, float(pol[k]))
        for k, a in SOURCE_ATTRS.items():
            if k in spec:
                setattr(sd, a, spec[k] if isinstance(spec[k], bool) else float(spec[k]))
        for k, (a, names) in SOURCE_ENUMS.items():
            if k in spec:
                setattr(sd, a, enum_member(type(getattr(sd, a)), names[next(iter(names))], names[spec[k]], f"{label}.{k}"))
        if "array" in spec:
            arr = spec["array"]
            sd.ArrayType = enum_member(type(sd.ArrayType), "None", ARRAY_TYPES[arr["type"]], f"{label}.array.type")
            for k, a in ARRAY_ATTRS.items():
                if k in arr:
                    setattr(sd, a, int(arr[k]) if isinstance(arr[k], int) else float(arr[k]))
        if "color" in spec:
            c = spec["color"]
            mode = COLOR_MODES[c["mode"]]
            sd.SourceColor = enum_member(type(sd.SourceColor), "SystemWavelengths", mode, f"{label}.color.mode")
            sub = getattr(sd.SourceColorSettings, f"_S_{mode}")
            allowed = [k for k, a in COLOR_ATTRS.items() if hasattr(sub, a)]
            for k, v in c.items():
                if k == "mode":
                    continue
                if k not in allowed:
                    raise SaosError(ErrorCode.BAD_ARGS, f"{label}.color: the {c['mode']} mode has no {k}", {"fields": allowed})
                if k == "file":
                    v = pick_name([str(n) for n in sub.GetAvailableSpectrumFiles()], v, f"{label}.color.file")
                setattr(sub, COLOR_ATTRS[k], v if isinstance(v, (str, int)) and not isinstance(v, bool) else float(v))
    check_back(label, spec, read_source(obj))


def set_type_options(zosapi, obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member

    td = obj.TypeData
    with _named(label):
        for k, v in spec.items():
            attr = TYPE_ATTRS[k]
            if k == "rays_ignore":
                v = enum_member(type(td.RaysIgnoreObject), "Never", RAYS_IGNORE[v], f"{label}.{k}")
            elif k in ("consider", "ignore"):
                v = " ".join(str(n) for n in v)
            setattr(td, attr, v)
    check_back(label, spec, read_type_options(obj))


def set_diffraction(zosapi, obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member, pick_name

    dd = obj.DiffractionData
    if not bool(dd.IsDiffractionAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no Diffraction tab")
    with _named(label):
        dd.Split = enum_member(type(dd.Split), "DontSplitByOrder", DIFFRACTION_SPLIT[spec["split"]], f"{label}.split")
        if "dll" in spec:
            dd.DLL = pick_name([str(n) for n in dd.GetAvailableDLLs()], spec["dll"], f"{label}.dll")
        for k, a in (("start_order", "StartOrder"), ("stop_order", "StopOrder")):
            if k in spec:
                setattr(dd, a, int(spec[k]))
        n = int(dd.NumberOfParameters)
        for side, getname, setter in (("reflect", dd.GetReflectParameterName, dd.SetReflectParameterValue),
                                      ("transmit", dd.GetTransmitParamaterName, dd.SetTransmitParameterValue)):
            names = [str(getname(i)) for i in range(n)]
            for name, value in (spec.get(side) or {}).items():
                i = next((j for j, m in enumerate(names) if m.strip().lower() == name.strip().lower()), None)
                if i is None:
                    raise SaosError(ErrorCode.BAD_ARGS, f"{label}.{side}: {dd.DLL} has no parameter {name!r}", {"parameters": names})
                setter(i, float(value))
    check_back(label, spec, read_diffraction(obj))


def set_index(zosapi, obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member, pick_name

    idx = obj.IndexData
    if not bool(idx.IsIndexAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no Index tab")
    kind = INDEX_TYPES[spec["type"]]
    with _named(label):
        idx.IndexType = enum_member(type(idx.IndexType), "Isotropic", kind, f"{label}.type")
        sub = getattr(idx.ModelSettings, f"_S_{kind}", None)
        if spec["type"] == "birefringent":
            sub.Ax, sub.Ay, sub.Az = (float(v) for v in spec["axis"])
            for k, a in (("mode", "Mode"), ("reflections", "Reflections")):
                if k in spec:
                    current = getattr(sub, a)
                    setattr(sub, a, enum_member(type(current), str(current), spec[k], f"{label}.{k}"))
        elif spec["type"] == "grin":
            sub.DLL = pick_name([str(n) for n in sub.GetAvailableDLLs()], spec["dll"], f"{label}.dll")
            if "file" in spec:
                sub.File = pick_name([str(n) for n in sub.GetAvailableFiles()], spec["file"], f"{label}.file")
            if "max_step" in spec:
                sub.MaximumStepSize = float(spec["max_step"])
            names = [str(sub.GetParameterName(i)) for i in range(int(sub.NumberOfParameters))]
            for name, value in spec["params"].items():
                i = next((j for j, m in enumerate(names) if m.strip().lower() == name.strip().lower()), None)
                if i is None:
                    raise SaosError(ErrorCode.BAD_ARGS, f"{label}.params: {sub.DLL} has no parameter {name!r}", {"parameters": names})
                sub.SetParameterValue(i, float(value))
    check_back(label, spec, read_index(obj))


def apply_units(zosapi, system, p: dict[str, Any]) -> None:
    from saos.backend.zos import enum_member

    u = system.SystemData.Units
    if "source_units" in p:
        u.SourceUnits = enum_member(type(u.SourceUnits), "Watts", SOURCE_UNITS[p["source_units"]], "source_units")
    if "analysis_units" in p:
        u.AnalysisUnits = enum_member(type(u.AnalysisUnits), "WattsPerCMSq", ANALYSIS_UNITS[p["analysis_units"]], "analysis_units")
    got = units(system)
    for k in ("source_units", "analysis_units"):
        if k in p and got[k] != p[k]:
            raise SaosError(ErrorCode.BAD_ARGS, f"{k} did not take {p[k]!r} (now {got[k]!r})")


def units(system) -> dict[str, str]:
    u = system.SystemData.Units
    return {"source_units": {v: k for k, v in SOURCE_UNITS.items()}.get(str(u.SourceUnits), str(u.SourceUnits)),
            "analysis_units": {v: k for k, v in ANALYSIS_UNITS.items()}.get(str(u.AnalysisUnits), str(u.AnalysisUnits))}


def _type_settings(o, target, spec: dict[str, Any], label: str):
    from saos.backend.zos import pick_name

    ts = o.GetObjectTypeSettings(target)
    for key, req, attr, lister in (("file", "RequiresFile1", "FileName1", "GetFileNames1"), ("file2", "RequiresFile2", "FileName2", "GetFileNames2")):
        needed = bool(getattr(ts, req))
        if not needed and key in spec:
            raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {spec['type']} takes no {key}")
        if needed:
            names = [str(n) for n in (getattr(ts, lister)() or [])]
            if key not in spec:
                raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {spec['type']} needs {key}, one of the files OpticStudio lists "
                                                    "(put your own file in the matching folder under Documents/Zemax/Objects first)",
                                {"choices": names})
            setattr(ts, attr, pick_name(names, spec[key], f"{label}.{key}"))
    return ts


def set_face(zosapi, face, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member, pick_name

    with _named(label):
        if "profile" in spec:
            face.UseProfile(pick_name([str(n) for n in face.GetAvailableProfiles()], spec["profile"], f"{label}.profile"))
        else:
            if bool(face.IsProfile):
                face.UseCustomSettings()
            if "is" in spec:
                face.FaceIs = enum_member(type(face.FaceIs), "ObjectDefault", FACE_IS[spec["is"]], f"{label}.is")
            if "coating" in spec:
                face.Coating = pick_name([str(n) for n in face.GetAvailableCoatings()], spec["coating"], f"{label}.coating")
            sc = spec.get("scatter")
            if sc is not None:
                model = SCATTER_MODELS[sc["model"]]
                settings = face.CreateScatterModelSettings(enum_member(zosapi.Editors.NCE.ObjectScatteringTypes, "None", model, f"{label}.scatter.model"))
                impl = getattr(settings, f"_S_{model}")
                if sc["model"] in SCATTER_NAME_ATTRS:
                    reflect, transmit, lister = SCATTER_NAME_ATTRS[sc["model"]]
                    names = [str(n) for n in getattr(impl, lister)()]
                    for k, attr in (("reflect", reflect), ("transmit", transmit)):
                        if k in sc:
                            setattr(impl, attr, pick_name(names, sc[k], f"{label}.scatter.{k}"))
                for k, attr in SCATTER_ATTRS.items():
                    if k not in sc:
                        continue
                    if k in SCATTER_LISTS:
                        setattr(impl, attr, pick_name([str(n) for n in getattr(impl, SCATTER_LISTS[k])()], sc[k], f"{label}.scatter.{k}"))
                    else:
                        setattr(impl, attr, float(sc[k]))
                if sc.get("params"):
                    names = [str(impl.GetParameterName(i)) for i in range(int(impl.NumberOfParameters))]
                    for name, value in sc["params"].items():
                        k = next((i for i, n in enumerate(names) if n.strip().lower() == name.strip().lower()), None)
                        if k is None:
                            raise SaosError(ErrorCode.BAD_ARGS, f"{label}.scatter.params: {impl.DLLName} has no parameter {name!r}", {"parameters": names})
                        impl.SetParameterValue(k, float(value))
                face.ChangeScatterModelSettings(settings)
                if "rays" in sc:
                    face.NumberOfRays = int(sc["rays"])
    got = read_face(face)
    expect = {k: spec[k] for k in ("is", "profile") if k in spec}
    if "coating" in spec:
        expect["coating"] = spec["coating"]
    problems = [k for k, v in expect.items() if str(got.get(k, "NONE" if k == "coating" else "")).upper() != str(v).upper()]
    sc = spec.get("scatter")
    if sc is not None:
        gs = got["scatter"]
        for k, v in sc.items():
            if k == "params":
                bad = [n for n, x in v.items() if not any(n.lower() == m.lower() and math.isclose(y, x, rel_tol=1e-9, abs_tol=1e-15) for m, y in gs.get("params", {}).items())]
                problems += [f"scatter.params.{n}" for n in bad]
            elif isinstance(v, str) and k != "model":
                if str(gs.get(k, "")).upper() != v.upper():
                    problems.append(f"scatter.{k}")
            elif k == "model" and gs.get("model") != v:
                problems.append("scatter.model")
            elif isinstance(v, (int, float)) and not math.isclose(float(gs.get(k, math.nan)), float(v), rel_tol=1e-9, abs_tol=1e-15):
                problems.append(f"scatter.{k}")
    if problems:
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: OpticStudio did not take {', '.join(problems)}", {"requested": spec, "actual": got})


def set_faces(zosapi, obj, faces: dict[str, dict[str, Any]], label: str) -> None:
    cs = obj.CoatScatterData
    if not bool(cs.IsCoatScatterAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no face properties")
    count = int(cs.NumberOfFaces)
    names = [str(cs.GetFaceData(k).FaceName) for k in range(count)]
    for key, spec in faces.items():
        targets = range(count) if key == "all" else [int(key)]
        if key != "all" and int(key) >= count:
            raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has faces 0–{count - 1}, not {key}", {"faces": names})
        for k in targets:
            set_face(zosapi, cs.GetFaceData(k), spec, f"{label}.{key}" if key != "all" else f"{label}.all (face {k})")


def set_scatter_to(obj, spec: dict[str, Any], label: str) -> None:
    from saos.backend.zos import _named, enum_member

    st = obj.ScatterToData
    if not bool(st.IsScatterToAvailable):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: {obj.TypeName} has no Scatter To settings")
    with _named(label):
        if "objects" in spec:
            st.ScatterToMethod = enum_member(type(st.ScatterToMethod), "ScatterToList", "ScatterToList", label)
            st.ScatterToList = " ".join(str(n) for n in spec["objects"])
        else:
            st.ScatterToMethod = enum_member(type(st.ScatterToMethod), "ScatterToList", "ImportanceSampling", label)
            for i in range(1, int(st.NumberOfRayData) + 1):
                row = st.GetRayData(i)
                r = spec["importance"][i - 1] if i <= len(spec["importance"]) else {"towards": 0, "size": 0.0, "limit": 1.0}
                row.Towards, row.Size, row.Limit = int(r["towards"]), float(r["size"]), float(r["limit"])
                st.SetRayData(i, row)
    got = read_scatter_to(obj) or {}
    if "objects" in spec:
        ok = sorted(got.get("objects", [])) == spec["objects"]
    else:
        rows = got.get("importance", [])
        ok = len(rows) == len(spec["importance"]) and all(
            a["towards"] == b["towards"] and math.isclose(a["size"], b["size"], rel_tol=1e-9) and math.isclose(a["limit"], b["limit"], rel_tol=1e-9, abs_tol=1e-15)
            for a, b in zip(rows, spec["importance"]))
    if not ok:
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}: OpticStudio did not take {spec}", {"actual": got})


def build_object(backend, zosapi, system, number: int, spec: dict[str, Any], prefix: str = "") -> None:
    from saos.backend.zos import _named, enum_member, set_cell

    nce = system.NCE
    label = f"{prefix}objects[{number}]"
    o = nce.GetObjectAt(number)
    with _named(f"{label}.type"):
        target = enum_member(zosapi.Editors.NCE.ObjectType, "CylinderVolume", spec["type"], f"{label}.type")
        o.ChangeType(_type_settings(o, target, spec, label))
    if str(o.Type) != str(target):
        raise SaosError(ErrorCode.BAD_ARGS, f"{label}.type did not take {spec['type']!r} (now {o.Type})")
    files = type_files(o)
    for key in ("file", "file2"):
        if key in spec and files.get(key, "").upper() != spec[key].upper():
            raise SaosError(ErrorCode.BAD_ARGS, f"{label}.{key} did not take {spec[key]!r} (now {files.get(key)!r})")
    if not files:
        o.Comment = spec["comment"]
    for attr, key in (("RefObject", "ref"), ("InsideOf", "inside_of")):
        with _named(f"{label}.{key}"):
            setattr(o, attr, spec[key])
        if int(getattr(o, attr)) != spec[key]:
            raise SaosError(ErrorCode.BAD_ARGS, f"{label}.{key} did not take {spec[key]} (now {getattr(o, attr)})")
    for attrs, key in ((("XPosition", "YPosition", "ZPosition"), "position"), (("TiltAboutX", "TiltAboutY", "TiltAboutZ"), "tilt")):
        for attr, value in zip(attrs, spec[key]):
            setattr(o, attr, value)
            if not math.isclose(float(getattr(o, attr)), value, rel_tol=1e-12, abs_tol=1e-15):
                raise SaosError(ErrorCode.BAD_ARGS, f"{label}.{key} did not take {spec[key]}")
    if "material" in spec:
        material = spec["material"]
        if isinstance(material, dict):
            model = material["model"]
            with _named(f"{label}.material"):
                solve = o.MaterialCell.CreateSolveType(zosapi.Editors.SolveType.MaterialModel)
                data = solve._S_MaterialModel
                data.IndexNd, data.AbbeVd, data.dPgF = model["nd"], model["vd"], model["dpgf"]
                o.MaterialCell.SetSolveData(solve)
        else:
            name = material if material in ("", "ABSORB") else backend._check_material(material)
            o.Material = name
            if str(o.Material).upper() != name:
                raise SaosError(ErrorCode.BAD_ARGS, f"{label}.material did not take {name!r} (now {o.Material!r})")
    cells = None
    for key, value in spec.get("params", {}).items():
        cell = param_cell(zosapi, o, label, key, cells)
        with _named(f"{label}.params.{key}"):
            set_cell(cell, value, f"{label}.params.{key}")
    if spec.get("volume_physics") is not None:
        set_volume_physics(zosapi, o, spec["volume_physics"], f"{label}.volume_physics")
    if spec.get("faces"):
        set_faces(zosapi, o, spec["faces"], f"{label}.faces")
    if spec.get("scatter_to"):
        set_scatter_to(o, spec["scatter_to"], f"{label}.scatter_to")
    for key, setter in (("source", set_source), ("type_options", set_type_options), ("diffraction", set_diffraction), ("index_model", set_index)):
        if spec.get(key):
            setter(zosapi, o, spec[key], f"{label}.{key}")


def check_model_index(system, number: int, spec: dict[str, Any], primary_um: float, prefix: str = "") -> None:
    material = spec.get("material")
    if not isinstance(material, dict):
        return
    n = indices(system, number, int(system.SystemData.Wavelengths.NumberOfWavelengths))
    nd = material["model"]["nd"]
    if n is None or (0.4 <= primary_um <= 0.8 and abs(n[0] - nd) > 0.05) or n[0] <= 1.0:
        raise SaosError(ErrorCode.BAD_ARGS, f"{prefix}objects[{number}].material: the model glass nd {nd} reads back as index {n}")


def drawing(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in items:
        shape = geometry.object_outline(item)
        entry = {"index": item["index"], "type": item["type"], "type_label": item["type_label"], "kind": item["kind"],
                 "comment": item["comment"], "material": item["material"]}
        if shape is not None and item.get("global"):
            entry["edges"] = [geometry.to_global(e, item["global"]) for e in shape["edges"]]
            entry["section"] = [geometry.to_global(e, item["global"]) for e in shape["section"]]
            entry["closed"] = shape["closed"]
            if "point" in shape:
                entry["point"] = geometry.to_global([shape["point"]], item["global"])[0]
        elif item.get("mesh_edges"):
            entry.update(edges=item["mesh_edges"], section=item["mesh_section"], closed=True, mesh=True)
        else:
            entry["undrawn"] = True
        out.append(entry)
    return out


def trace(system, *, split: bool = True, scatter: bool = True, polarization: bool = True, ignore_errors: bool = True,
          seed: int | None = None, cores: int | None = None, clear: bool = True, save_rays: str | None = None,
          zrd_format: str = "CompressedFullData", ray_filter: str = "", max_seconds: float | None = None,
          on_progress: Callable[[float], None] | None = None, should_cancel: Callable[[], bool] | None = None) -> dict[str, Any]:
    from saos.budget import Budget
    Budget(max_seconds)
    tool = system.Tools.OpenNSCRayTrace()
    if tool is None:
        raise SaosError(ErrorCode.ZOS_ERROR, "cannot open the NSC ray trace tool (another tool is open, or the system is not non-sequential)")
    stopped_by = None
    try:
        tool.SplitNSCRays, tool.ScatterNSCRays, tool.UsePolarization, tool.IgnoreErrors = split, scatter, polarization, ignore_errors
        if seed is not None:
            tool.SetRandomSeed(int(seed))
        if cores:
            tool.NumberOfCores = int(cores)
        if save_rays:
            tool.SaveRays = True
            tool.SaveRaysFile = save_rays
            tool.ZRDFormat = getattr(type(tool.ZRDFormat), zrd_format)
            tool.Filter = ray_filter or ""
        if clear:
            tool.ClearDetectors(0)
        started = time.monotonic()
        tool.Run()
        last = -1.0
        while bool(tool.IsRunning):
            time.sleep(0.25)
            progress = float(tool.Progress)
            if on_progress is not None and progress != last:
                on_progress(progress)
                last = progress
            if should_cancel is not None and should_cancel():
                stopped_by = "cancel"
            elif max_seconds is not None and time.monotonic() - started > max_seconds:
                stopped_by = "timeout"
            if stopped_by:
                tool.Cancel()
                tool.WaitForCompletion()
                break
        return {"seconds": round(time.monotonic() - started, 2), "succeeded": bool(tool.Succeeded) and stopped_by is None,
                "stopped_by": stopped_by, "error": str(tool.ErrorMessage) if tool.ErrorMessage else None,
                "dead_ray_errors": float(tool.DeadRayErrors), "dead_ray_threshold": float(tool.DeadRayThreshold),
                "total_energy": float(tool.GetTotalRayEnergy()), "cores": int(tool.NumberOfCores),
                "options": {"split": split, "scatter": scatter, "polarization": polarization, "ignore_errors": ignore_errors, "seed": seed}}
    finally:
        tool.Close()


def ray_hits(zosapi, system, zrd: str, objects: list[int], ray_filter: str = "", max_rays: int | None = None) -> dict[str, list]:
    reader = system.Tools.OpenRayDatabaseReader()
    if reader is None:
        raise SaosError(ErrorCode.ZOS_ERROR, "cannot open the ray database reader (another tool is open)")
    wanted = set(objects)
    out: dict[str, list] = {k: [] for k in ("x", "y", "z", "l", "m", "n", "intensity", "wave", "object", "ray")}
    try:
        reader.ZRDFile = zrd
        reader.Filter = ray_filter or ""
        reader.RunAndWaitForCompletion()
        if not bool(reader.Succeeded):
            raise SaosError(ErrorCode.ZOS_ERROR, f"cannot read {zrd}: {reader.ErrorMessage}")
        res = reader.GetResults()
        status = zosapi.Tools.RayTrace.RayStatus(0)
        next_ray, next_segment = res.ReadNextResult, res.ReadNextSegmentFull
        blank = (*([0] * 5), status, *([0.0] * 14), 0, 0, *([0.0] * 7))
        rays = 0
        while max_rays is None or rays < max_rays:
            r = next_ray(0, 0, 0.0, 0)
            if not r[0]:
                break
            rays += 1
            for _ in range(int(r[4])):
                g = next_segment(*blank)
                if int(g[3]) in wanted:
                    for k, v in zip(("x", "y", "z", "l", "m", "n"), g[7:13]):
                        out[k].append(float(v))
                    out["intensity"].append(float(g[19]))
                    out["wave"].append(int(r[2]))
                    out["object"].append(int(g[3]))
                    out["ray"].append(int(r[1]))
        out["rays_read"] = [rays]
        return out
    finally:
        reader.Close()


def _param(zosapi, obj, header: str) -> float:
    from saos.backend.zos import cell_value

    return cell_value(param_cell(zosapi, obj, f"object {obj.ObjectNumber}", header))


def _grid(arr) -> list[list[float]]:
    from saos.backend.analysis import net_doubles

    return net_doubles(arr, int(arr.GetLength(0)), int(arr.GetLength(1))).tolist()


def detector(zosapi, system, number: int, grid: bool = False) -> dict[str, Any]:
    nce = system.NCE
    if not 1 <= number <= int(nce.NumberOfObjects):
        raise SaosError(ErrorCode.BAD_ARGS, f"object {number} out of range 1–{nce.NumberOfObjects}")
    o = nce.GetObjectAt(number)
    kind = str(o.Type)
    if kind_of(kind) != "detector":
        raise SaosError(ErrorCode.BAD_ARGS, f"object {number} is a {o.TypeName}, not a detector")
    nsdd = zosapi.Editors.MFE.MeritOperandType.NSDD
    value = lambda pix: float(system.MFE.GetOperandValue(nsdd, 1, number, pix, 0, 0, 0, 0, 0))
    ok, nx, ny = nce.GetDetectorDimensions(number, 0, 0)
    out: dict[str, Any] = {"object": number, "comment": str(o.Comment), "type": kind}
    if kind == "DetectorPolar":
        pt = zosapi.Editors.NCE.PolarDetectorDataType
        power = nce.GetAllPolarDetectorDataSafe(number, pt.Power)
        cells = _grid(power)
        out.update(power=sum(map(sum, cells)), hits=None, peak_pixel_power=max(map(max, cells)), pixels=[int(nx), int(ny)],
                   note="rows are azimuth pixels, columns radial (polar-angle) pixels")
        if grid:
            out["power_grid"] = cells
            out["intensity_grid"] = _grid(nce.GetAllPolarDetectorDataSafe(number, pt.PowerSolidAngle))
        return out
    if kind == "DetectorColor":
        flat = nce.GetAllColorDetectorDataSafe(number, False, 1)
        values = [float(flat[i, 0]) for i in range(flat.GetLength(0))]
        px, py = int(_param(zosapi, o, "# X Pixels")), int(_param(zosapi, o, "# Y Pixels"))
        out.update(power=sum(values), hits=None, peak_pixel_power=max(values) if values else 0.0, pixels=[px, py])
        if grid:
            out["power_grid"] = [values[r * px:(r + 1) * px] for r in range(py)]
        return out
    out.update(power=value(0), hits=int(value(-3)), peak_pixel_power=value(-1), pixels=[int(nx), int(ny)] if ok else None)
    if kind == "DetectorVolume":
        vx, vy, vz = (int(_param(zosapi, o, h)) for h in ("# X Pixels", "# Y Pixels", "# Z Pixels"))
        flat = nce.GetAllDetectorDataSafe(number, 0)
        values = [float(flat[i, 0]) for i in range(flat.GetLength(0))]
        out.update(pixels=[vx, vy, vz], hits=None, peak_pixel_power=max(values) if values else 0.0,
                   note="the total counts a ray once per voxel layer it crosses")
        if grid:
            out["power_grid"] = [[values[vx * vy * z + vx * y:vx * vy * z + vx * (y + 1)] for y in range(vy)] for z in range(vz)]
        return out
    if grid:
        out["power_grid"] = _grid(nce.GetAllDetectorDataSafe(number, 0))
        out["irradiance_grid"] = _grid(nce.GetAllDetectorDataSafe(number, 1))
    return out


_MESH_CACHE: dict[str, Any] = {}
MESH_CACHE_SIZE = 64
MAX_EDGES = 3000


def parse_stl(data: bytes) -> list[tuple[tuple[float, float, float], ...]]:
    import struct

    if len(data) >= 84:
        count = struct.unpack_from("<I", data, 80)[0]
        if 84 + 50 * count == len(data):
            tris = []
            for k in range(count):
                v = struct.unpack_from("<12f", data, 84 + 50 * k)
                tris.append((tuple(v[3:6]), tuple(v[6:9]), tuple(v[9:12])))
            return tris
    pts = [tuple(float(x) for x in line.split()[1:4]) for line in data.decode("latin1").splitlines() if line.strip().startswith("vertex")]
    return [tuple(pts[i:i + 3]) for i in range(0, len(pts) - 2, 3)]


def export_mesh(system, number: int, folder) -> list | None:
    from pathlib import Path

    tool = system.Tools.OpenExportCAD()
    if tool is None:
        return None
    path = Path(folder) / f"object{number}.stl"
    try:
        tool.FileType = getattr(type(tool.FileType), "STL")
        tool.FirstObject, tool.LastObject = number, number
        tool.OutputFileName = str(path)
        tool.RunAndWaitForCompletion()
        ok = bool(tool.Succeeded)
    finally:
        tool.Close()
    if not ok or not path.is_file():
        return None
    try:
        return parse_stl(path.read_bytes())
    finally:
        path.unlink(missing_ok=True)


def mesh_edges(tris: list, angle_deg: float = 20.0) -> list[list[list[float]]]:
    def key(p):
        return tuple(round(c, 6) for c in p)

    def normal(t):
        a, b, c = t
        u = [b[i] - a[i] for i in range(3)]
        v = [c[i] - a[i] for i in range(3)]
        n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
        s = math.sqrt(sum(x * x for x in n)) or 1.0
        return [x / s for x in n]

    faces: dict[tuple, list] = {}
    for t in tris:
        n = normal(t)
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            k = tuple(sorted((key(a), key(b))))
            faces.setdefault(k, []).append(n)
    cos_limit = math.cos(math.radians(angle_deg))
    out = [[list(a), list(b)] for (a, b), ns in faces.items()
           if len(ns) == 1 or (len(ns) == 2 and sum(x * y for x, y in zip(*ns)) < cos_limit)]
    step = max(1, len(out) // MAX_EDGES)
    return out[::step]


def mesh_section(tris: list) -> list[list[list[float]]]:
    out = []
    for t in tris:
        pts = []
        for a, b in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            if (a[0] > 0) != (b[0] > 0) and a[0] != b[0]:
                s = a[0] / (a[0] - b[0])
                pts.append([0.0, a[1] + s * (b[1] - a[1]), a[2] + s * (b[2] - a[2])])
        if len(pts) == 2:
            out.append(pts)
    step = max(1, len(out) // MAX_EDGES)
    return out[::step]


def attach_meshes(system, items: list[dict[str, Any]]) -> None:
    import json
    import tempfile

    todo = [it for it in items if geometry.object_outline(it) is None]
    if not todo:
        return
    with tempfile.TemporaryDirectory(prefix="saos-mesh-") as folder:
        for it in todo:
            key = json.dumps({k: it.get(k) for k in ("type", "file", "params", "position", "tilt", "ref", "inside_of", "global")},
                             sort_keys=True, default=str)
            if key not in _MESH_CACHE:
                tris = export_mesh(system, it["index"], folder)
                _MESH_CACHE[key] = None if not tris else {
                    "tris": tris, "edges": mesh_edges(tris), "section": mesh_section(tris),
                    "box": [[min(p[k] for t in tris for p in t) for k in range(3)], [max(p[k] for t in tris for p in t) for k in range(3)]]}
                while len(_MESH_CACHE) > MESH_CACHE_SIZE:
                    _MESH_CACHE.pop(next(iter(_MESH_CACHE)))
            mesh = _MESH_CACHE[key]
            if mesh is not None:
                it["mesh_tris"] = mesh["tris"]
                it["mesh_edges"], it["mesh_section"], it["mesh_box"] = mesh["edges"], mesh["section"], mesh["box"]
