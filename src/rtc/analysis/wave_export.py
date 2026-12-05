"""把像面波前和 Zernike 拟合转换成逐点网格、系数和文本数值。"""

from __future__ import annotations

import re

import numpy as np

from . import diffraction, huygens, wavefront, zernike

KINDS = {f"Zernike{kind.title()}Coefficients": kind for kind in ("fringe", "standard", "annular")}
NAMES = ("FftMtf", "FftPsf", "HuygensPsf", "HuygensMtf", "WavefrontMap", *KINDS, "ZernikeCoefficientsVsField")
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


def _fft(name, source, options):
    lens = source.lens_view()
    psf = name == "FftPsf"
    allowed = {"Field", "Wavelength", "SampleSize", "Type", "Surface", "UsePolarization"}
    allowed.update({"ImageDelta", "Normalize", "OutputSize"} if psf else {"ShowDiffractionLimit", "MaximumFrequency"})
    if extra := options.keys() - allowed:
        raise ValueError(f"unknown {name} settings {sorted(extra)}")
    if options.get("Surface", "Image") not in ("Image", "image", len(lens.surfaces)-1) or _boolean(options, "UsePolarization"):
        raise NotImplementedError("FFT analyses support the unpolarized image surface")
    field = options.get("Field", int(psf))
    wave = options.get("Wavelength", 0)
    for key, value, lower, upper in (("Field", field, int(psf), len(lens.fields)), ("Wavelength", wave, 0, len(lens.active_wavelengths))):
        if isinstance(value, bool) or not isinstance(value, int) or not lower <= value <= upper:
            raise ValueError(f"{key} must be an integer from {lower} to {upper}")
    waves = [(source.system(wave), 1.)] if wave else [(source.system(i), wt) for i, (_, wt) in enumerate(lens.active_wavelengths, 1) if wt > 0]
    if not waves:
        raise ValueError("no wavelength with positive weight")
    scales = waves[0][0]._field_scale()
    fields = [tuple(v/scale if scale else 0. for v, scale in zip(row, scales)) for row in lens.fields]
    size = str(options.get("SampleSize", "PsfS_512x512" if psf else "S_64x64"))
    n = int(size) if size.isdecimal() else _size(size.removeprefix("Psf") if psf else size)
    if n not in (16, 32, 64, 128, 256, 512, 1024):
        raise NotImplementedError("FFT sampling must be a power of two from 16 to 1024")
    kind = options.get("Type", "Linear" if psf else "Modulation")
    if not psf and kind not in ("Modulation", "Real", "Imaginary", "SquareWave"):
        raise NotImplementedError(f"unsupported FFT MTF type {kind}")
    out = {"backend": "rtc", "status": "ok", "header": [name], "messages": [], "series": [], "grids": [], "problems": [],
           "message": None, "text_file": False, "settings": {"Field": field, "Wavelength": wave, "SampleSize": size, "Type": kind}}
    if psf:
        delta = float(options.get("ImageDelta", 0.))
        m = _size(str(options.get("OutputSize", f"PsfS_{2*n}x{2*n}")).removeprefix("Psf"))
        normalize = _boolean(options, "Normalize")
        try:
            values, dx = diffraction.fft_image(waves, *fields[field-1], n=n, delta=delta, output=m, normalize=normalize,
                                                kind=kind, polychromatic=wave == 0, experimental=True)
        except diffraction.Undersampled as exc:
            if waves[0][0].has_pose:
                raise NotImplementedError(f"FFT PSF on this tilted or decentred system requires finer pupil sampling: {exc}") from exc
            out.update(status="empty", message=str(exc), messages=[str(exc)])
            return out, None
        step = max(1, (m+255)//256)
        values = values[::step, ::step]
        out["settings"].update(ImageDelta=delta, OutputSize=f"PsfS_{m}x{m}", Normalize=normalize)
        out["grids"].append({"description": "Normalized" if normalize else "Values are not normalized.",
                             "nx": m, "ny": m, "dx": dx, "dy": dx, "min_x": -(m//2-1)*dx, "min_y": -(m//2-1)*dx,
                             "value_label": "None", "step": step, "values": values.tolist(),
                             "stats": {"min": values.min(), "max": values.max(), "mean": values.mean()}})
    else:
        top = options.get("MaximumFrequency", 0.)
        if isinstance(top, bool) or not isinstance(top, (int, float)) or not np.isfinite(top) or top < 0:
            raise ValueError("MaximumFrequency must be finite and nonnegative")
        limit = _boolean(options, "ShowDiffractionLimit")
        out["settings"].update(MaximumFrequency=top, ShowDiffractionLimit=limit)
        if top == 0 or kind == "SquareWave":
            cutoffs = []
            shortest = min(system.wavelength for system, _ in waves)
            reference = waves[0][0].primary_system() if wave == 0 else waves[0][0]
            if lens.afocal_unit:
                shortest = min(um for um, weight in lens.active_wavelengths if weight > 0)
                cutoffs.append(reference.angular_frequency_cutoff() * reference.wavelength / shortest)
            else:
                for h in fields:
                    try:
                        cutoffs.append(2*max(wavefront.marginal_na(reference, *h))/(.001*shortest))
                    except (ValueError, NotImplementedError):
                        continue
            if not cutoffs or max(cutoffs) <= 0:
                raise NotImplementedError("no field has a finite positive cutoff frequency")
            cutoff = max(cutoffs)
            quantum = 10.**(np.floor(np.log10(cutoff))-1)
            top = cutoff if kind == "SquareWave" else np.ceil(cutoff/quantum)*quantum
        freq = np.linspace(0., top, 300)
        dimension = "deg" if lens.field_type in ("ANGLE", "OP4") else "mm"
        selected = [field] if field else range(1, len(fields)+1)
        curves = [("Diff. Limit", (0., 0.), False)] if limit else []
        for i in selected:
            x, y, _ = lens.fields[i-1]
            curves.append((f"Field: {x:.4f}, {y:.4f} ({dimension})", fields[i-1], True))
        frequency_label = f"Angular Frequency in cycles per {lens.afocal_unit}" if lens.afocal_unit else "Spatial Frequency in cycles per mm"
        for label, h, aberrated in curves:
            try:
                result = diffraction.mtf(waves, *h, freq, n, aberrated, kind=kind, display_top=top, polychromatic=wave == 0)
            except (ValueError, NotImplementedError, FloatingPointError) as exc:
                out["problems"].append({"part": label, "kind": "computation", "message": str(exc)})
                continue
            out["series"].append({"description": label, "x_label": frequency_label, "x": freq.tolist(),
                                  "y": {dim.title(): result[dim].tolist() for dim in ("tangential", "sagittal")}})
        if out["problems"]:
            out["status"] = "partial" if out["series"] else "empty"
    return out, None


def evaluate(name, source, options):
    """在镜头的当前结构上执行指定分析，返回可序列化的数值及文本表。"""
    if name in ("HuygensPsf", "HuygensMtf"):
        psf = name == "HuygensPsf"
        allowed = {"Field", "Wavelength", "PupilSampleSize", "ImageSampleSize", "ImageDelta", "Type", "UsePolarization"}
        allowed.update(("UseCentroid", "Normalize") if psf else ("MaximumFrequency",))
        if extra := options.keys()-allowed:
            raise NotImplementedError(f"unsupported {name} settings {sorted(extra)}")
        kind = "Linear" if psf else "Modulation"
        if options.get("Type", kind) != kind or _boolean(options, "UsePolarization"):
            raise NotImplementedError(f"{name} supports unpolarized {kind} data")
        pupil = _size(options.get("PupilSampleSize", "S_32x32"))
        pixels = _size(options.get("ImageSampleSize", "S_32x32"))
        field = options.get("Field", int(psf))
        if isinstance(field, bool) or not isinstance(field, int) or field < int(psf):
            raise ValueError("invalid field number")
        selected = [field] if field else range(1, len(source.lens_view().fields)+1)
        out = {"backend": "rtc", "status": "ok", "header": [name], "message": None, "messages": [], "settings": dict(options),
               "text_file": False, "series": [], "problems": [], "grids": []}
        for number in selected:
            values, dx = huygens.field_image(source, options.get("Wavelength", 0), number, pupil, pixels,
                                              float(options.get("ImageDelta", 0.)), _boolean(options, "Normalize"),
                                              centroid=_boolean(options, "UseCentroid", not psf))
            if psf:
                step = max(1, (pixels+255)//256)
                sampled = values[::step, ::step]
                out["grids"].append({"description": "", "nx": pixels, "ny": pixels, "min_x": -(pixels//2)*dx,
                                     "min_y": -(pixels//2)*dx, "dx": dx, "dy": dx, "value_label": "None", "step": step,
                                     "values": sampled.tolist(), "stats": {"min": sampled.min(), "max": sampled.max(), "mean": sampled.mean()}})
            else:
                native = np.arange(pixels)*1000/((2*pixels-1)*dx)
                top = float(options.get("MaximumFrequency", 0.))
                if not np.isfinite(top) or top < 0.:
                    raise ValueError("maximum frequency must be finite and nonnegative")
                if top and top != native[-1]:
                    raise NotImplementedError("a custom maximum frequency for Huygens MTF is not reconciled")
                frequencies = np.linspace(0., native[-1], 300)
                curves = {}
                for axis, label in ((1, "Tangential"), (0, "Sagittal")):
                    line = values.sum(axis=axis)
                    modulation = abs(np.fft.fft(line, 2*pixels)[:pixels])/line.sum()
                    if axis == 0:
                        # 24.1 的弧矢曲线将最后一个频率节点置零，轴对称光瞳也如此。
                        modulation[-1] = 0.
                    curves[label] = np.clip(diffraction._display_curve(native, modulation, frequencies), 0., 1.).tolist()
                out["series"].append({"description": f"Field {number}", "x_label": "Spatial Frequency in cycles per mm",
                                      "x": frequencies.tolist(), "y": curves})
        return out, None
    if name in ("FftPsf", "FftMtf"):
        return _fft(name, source, options)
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
