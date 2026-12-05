"""把像面波前和 Zernike 拟合转换成逐点网格、系数和文本数值。"""

from __future__ import annotations

import re

import numpy as np

from . import wavefront, zernike

KINDS = {f"Zernike{kind.title()}Coefficients": kind for kind in ("fringe", "standard", "annular")}
NAMES = ("WavefrontMap", *KINDS, "ZernikeCoefficientsVsField")
LABELS = {-8: "Peak to Valley (to centroid)", -7: "Peak to Valley (to chief)", -5: "RMS (to chief)",
          -4: "RMS (to centroid)", -3: "Variance", -2: "Strehl Ratio (Est)", -1: "RMS fit error", 0: "Maximum fit error"}


def _size(value):
    match = re.fullmatch(r"S_(\d+)x\1", str(value))
    if match is None:
        raise ValueError("sampling must be a square SampleSizes enumeration such as S_64x64")
    return int(match[1])


def _integer(options, key, default, highest):
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= highest:
        raise ValueError(f"{key} must be an integer from 1 to {highest}")
    return value


def _boolean(options, key, default=False):
    value = options.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} must be boolean")
    return value


def _field_series(source, options):
    allowed = {"Wavelength", "Coefficients", "FieldScanDirection", "FieldDensity", "ZernikeCoefficientType",
               "SampleSize", "ObscurationFactor"}
    if extra := options.keys() - allowed:
        raise NotImplementedError(f"unsupported Zernike vs field settings {sorted(extra)}")
    lens = source.lens_view()
    if np.any(lens.vignetting):
        raise NotImplementedError("field scans with field vignetting factors are not reconciled")
    mode = str(options.get("ZernikeCoefficientType", "Fringe")).lower()
    limit = {"fringe": 37, "standard": 231, "annular": 231}.get(mode)
    if limit is None:
        raise ValueError("unknown Zernike coefficient type")
    terms = []
    for group in re.split(r"[,\s]+", str(options.get("Coefficients", "1-8")).strip()):
        if not (match := re.fullmatch(r"(\d+)(?:-(\d+))?", group)):
            raise ValueError("invalid Zernike coefficient range")
        lo, hi = int(match[1]), int(match[2] or match[1])
        if lo == hi == 0 and group == "0":
            lo, hi = 1, limit
        if not 1 <= lo <= hi <= limit or (terms and lo <= terms[-1]):
            raise ValueError("coefficient ranges must increase and stay within the selected basis")
        terms.extend(range(lo, hi+1))
    wave = _integer(options, "Wavelength", lens.primary_wave, len(lens.active_wavelengths))
    system = source.system(wave)
    direction = options.get("FieldScanDirection", "Plus_Y")
    if direction not in ("Plus_X", "Minus_X", "Plus_Y", "Minus_Y"):
        raise ValueError("invalid field scan direction")
    dimension = int(direction.endswith("Y"))
    size = _size(options.get("SampleSize", "S_64x64"))
    count = _integer(options, "FieldDensity", 20, 1000)
    extent = max(np.hypot(x, y) for x, y, _ in lens.fields)
    scale = system._field_scale()[dimension]
    if not scale and extent:
        raise NotImplementedError("field direction has no normalisation extent")
    fields = np.linspace(0, -extent if direction.startswith("Minus") else extent, count+1)
    series = {str(term): [] for term in terms}
    for coordinate in fields:
        point = [0., 0.]
        point[dimension] = coordinate/scale if scale else 0.
        result = zernike.fit(system, *point, kind=mode, size=size, terms=terms[-1],
                             epsilon=float(options.get("ObscurationFactor", .5)) if mode == "annular" else 0., experimental=True)
        for term in terms:
            series[str(term)].append(result.coefficients[term-1])
    rows = ["Field " + " ".join(series), *(" ".join(f"{v:.12g}" for v in row) for row in zip(fields, *series.values()))]
    return {"backend": "rtc", "status": "ok", "header": ["Zernike vs. Field"], "messages": [], "grids": [], "problems": [],
            "message": None, "settings": {"Wavelength": wave, **options}, "text_file": True,
            "series": [{"description": mode, "x_label": "Field", "x": fields.tolist(), "y": series}]}, "\n".join(rows) + "\n"


def evaluate(name, source, options):
    """在镜头的当前结构上执行指定分析，返回可序列化的数值及文本表。"""
    if name == "ZernikeCoefficientsVsField":
        return _field_series(source, options)
    lens = source.lens_view()
    is_map = name == "WavefrontMap"
    allowed = {"Field", "Wavelength", "Surface"}
    allowed.update(("Sampling", "UseExitPupil", "ReferenceToPrimary", "RemoveTilt", "Subaperture_X", "Subaperture_Y", "Subaperture_R")
                   if is_map else ("SampleSize", "MaximumNumberOfTerms", "ReferenceOBDToVertex", "Sx", "Sy", "Sr"))
    if name == "ZernikeAnnularCoefficients":
        allowed.add("Obscuration")
    if unsupported := options.keys() - allowed:
        raise NotImplementedError(f"{name}: unsupported settings {sorted(unsupported)}")
    if options.get("Surface", "image") not in ("image", "Image", len(lens.surfaces) - 1):
        raise NotImplementedError(f"{name} supports the image surface only")
    field = _integer(options, "Field", 1, len(lens.fields))
    wave = _integer(options, "Wavelength", lens.primary_wave, len(lens.active_wavelengths))
    system = source.system(wave)
    sx, sy = system._field_scale()
    fx, fy = lens.fields[field-1][:2]
    hx, hy = fx/sx if sx else 0., fy/sy if sy else 0.
    size = _size(options.get("Sampling" if is_map else "SampleSize", "S_64x64"))
    keys = ("Subaperture_X", "Subaperture_Y", "Subaperture_R") if is_map else ("Sx", "Sy", "Sr")
    sub = tuple(float(options.get(k, v)) for k, v in zip(keys, (0., 0., 1.)))
    out = {"backend": "rtc", "status": "ok", "header": [name], "messages": [], "series": [], "grids": [], "problems": [],
           "settings": {"Field": field, "Wavelength": wave, **options}, "message": None}
    if is_map:
        x, y, values = wavefront.samples(system, hx, hy, size, primary=_boolean(options, "ReferenceToPrimary"),
                                         exit_shape=_boolean(options, "UseExitPupil", True), subaperture=sub, experimental=True)
        ok = np.isfinite(values)
        if _boolean(options, "RemoveTilt"):
            values[ok] = wavefront.untilted(x[ok], y[ok], values[ok], keep_piston=True)
        step = max(1, (size + 255) // 256)
        sample = values[::step, ::step]
        finite = sample[np.isfinite(sample)]
        stats = {"min": finite.min(), "max": finite.max(), "mean": finite.mean()} if finite.size else None
        out["grids"].append({"description": "Wavefront (waves)", "nx": size, "ny": size, "dx": 2/(size-1), "dy": 2/(size-1),
                             "min_x": -1., "min_y": -1., "value_label": "None", "step": step,
                             "values": np.where(np.isfinite(sample), sample, None).tolist(), "stats": stats})
        out["text_file"] = False
        return out, None
    kind = KINDS[name]
    terms = _integer(options, "MaximumNumberOfTerms", 10 if kind == "annular" else 37, 37 if kind == "fringe" else 231)
    result = zernike.fit(system, hx, hy, kind=kind, size=size, terms=terms, subaperture=sub,
                         epsilon=float(options.get("Obscuration", .5)) if kind == "annular" else 0.,
                         vertex=_boolean(options, "ReferenceOBDToVertex"), experimental=True)
    out.update(coefficients=result.coefficients.tolist(), rays={LABELS[k]: v for k, v in result.rays.items() if k in LABELS},
               text_file=True)
    lines = [name, "From integration of the rays:", *(f"{k}: {v:.12g}" for k, v in out["rays"].items())]
    if kind == "standard":
        out["fitted"] = {LABELS[k]: v for k, v in result.fitted.items()}
        lines.extend(["From integration of the fitted coefficients:", *(f"{k}: {v:.12g}" for k, v in out["fitted"].items())])
    lines.extend(f"Z {term:3d} {value:.12g}" for term, value in enumerate(result.coefficients, 1))
    return out, "\n".join(lines) + "\n"
