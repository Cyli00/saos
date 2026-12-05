"""用评价函数的波前切向估计独立均匀制造偏差引起的 RMS 波前变化。"""

from copy import deepcopy
from types import SimpleNamespace

import numpy as np

from rtc.analysis.sampling import field_xy
from rtc.material.types import Catalog, Model
from rtc.tolerance.engine import _release_compensators, plan
from rtc.tolerance.irregularity import IRREGULAR, apply_irregular
from saos.backend.rtc_derivatives import Prescription, tangent
from saos.backend.rtc_merit import Segment


def wizard(lens, settings, glasses):
    """以主波长名义 RMS 配合制造灵敏度；TOLR 直接采用设置文件的预计准则。"""
    from rtc.system import OpticalSystem
    from saos.backend.rtc_merit import Row, _padded
    from saos.protocol import ErrorCode, SaosError

    method = settings.get("method", "sab")
    extra = set(settings) - {"criterion", "method", "start_at", "file" if method == "tolr" else "weight"}
    if extra or method not in ("sab", "sensitivity", "tolr"):
        raise SaosError(ErrorCode.BAD_ARGS, "as_built takes method sab, sensitivity or tolr; use weight or a TOLR file number")
    if method == "tolr":
        file = settings.get("file", 0)
        if type(file) is not int or not 0 <= file <= 999:
            raise SaosError(ErrorCode.BAD_ARGS, "TOLR file must be an integer between 0 and 999")
        return [Row("DMFS"), Row("TOLR", _padded([2, file]), weight=1.)]
    weight = settings.get("weight", 100. if method == "sab" else 1.)
    if type(weight) not in (float, int) or not np.isfinite(weight) or weight <= 0:
        raise SaosError(ErrorCode.BAD_ARGS, "as-built merit weight must be finite and positive")
    system = OpticalSystem(lens, glasses=glasses)
    weights = np.array([entry[2] for entry in lens.fields])
    if not len(weights) or (weights < 0).any() or weights.sum() <= 0:
        raise SaosError(ErrorCode.BAD_ARGS, "as-built merit needs positive total field weight")
    rows = [Row("DMFS")]
    wave = lens.primary_wave
    for i, fw in enumerate(weights / weights.sum(), 1):
        if fw:
            rows.append(Row("RWCE", _padded([3, wave, *field_xy(system, i)]), weight=fw))
    rows.append(Row("SABR" if method == "sab" else "ASBL", _padded([32, wave]), weight=weight))
    return rows


def _direction(lens, row, wavelength):
    surface = lens.surface(row.int1)
    op = row.op
    factor = 1.
    if op in IRREGULAR:
        name = f"par{IRREGULAR[op]}"
        if op in ("TIRX", "TIRY"):
            factor = np.degrees(1. / (2 * surface.semi_diameter))
    elif op == "TIRR":
        return {f"{row.int1}.par{i}": wavelength * .00025 for i in (5, 6)}
    elif op == "TRAD":
        if not surface.curvature or row.int2 not in (0, 1):
            raise ValueError("radius tolerance needs a finite radius and a valid unit")
        name = "curvature"
        factor = -surface.curvature / 100 if row.int2 else -surface.curvature**2
    elif op == "TFRN":
        name = "curvature"
        factor = wavelength * .001 / surface.semi_diameter**2
    elif op in ("TIND", "TABB"):
        if not isinstance(surface.material, (Catalog, Model)):
            raise ValueError("a glass tolerance requires optical glass")
        name = "nd" if op == "TIND" else "vd"
        if isinstance(surface.material, Catalog):
            name += "_offset"
    elif op in ("TCUR", "TCON", "TTHI", "TSDI"):
        name = {"TCUR": "curvature", "TCON": "conic", "TTHI": "thickness", "TSDI": "semi_diameter"}[op]
    elif op in ("TPAR", "CPAR"):
        name = f"par{row.int2}"
    elif op == "COMP" and row.int2 in (0, 1, 2):
        name = ("thickness", "curvature", "conic")[row.int2]
    else:
        raise NotImplementedError(f"ASBL does not support tolerance {op}")
    cells = {f"{row.int1}.{name}": factor}
    if op == "TTHI" and row.int1 != row.int2:
        cells[f"{row.int2}.thickness"] = -1.
    return cells


def wavefront_sensitivities(backend, nrd, wave):
    """返回各视场的去活塞波前与单位公差、补偿器切向，波数为单位。"""
    if not 4 <= nrd <= 128:
        raise ValueError("ASBL pupil grid must be between 4 and 128 rays across")
    lens = backend._lens_view()
    entries, controls = plan(lens)
    irregular = {row.int1: row for _, row, _, _ in entries if row.op in IRREGULAR or row.op == "TIRR"}
    if irregular or controls:
        from saos.backend.rtc import RtcBackend

        lens = deepcopy(lens)
        _release_compensators(lens, controls)
        for i, row in irregular.items():
            s = lens.surface(i)
            if s.type != "STANDARD":
                raise NotImplementedError("linear surface alignment tolerances require a standard nominal surface")
            apply_irregular(s, row, 0., 0.)
        trial = RtcBackend(None, glass_dir=backend.glasses.folder if backend.glasses else None,
                           standalone=backend.standalone, freeze_solves=backend.freeze_solves)
        trial.confirmed = backend.confirmed.copy()
        trial._adopt(lens, recompute=False)
        backend = trial
    primary = lens.active_wavelengths[lens.primary_wave - 1][0]
    columns = [_direction(lens, row, w) for _, row, w, _ in entries]
    columns += [_direction(lens, row, primary) for row in controls]
    if not entries:
        raise ValueError("ASBL requires at least one tolerance")
    keys = list(dict.fromkeys(k for col in columns for k in col))
    matrix = np.array([[col.get(k, 0.) for col in columns] for k in keys])
    p = Prescription(SimpleNamespace(backend=backend, keys=keys, rows=[], budget=None))
    if p.unsupported.any():
        raise NotImplementedError("ASBL cannot differentiate this tolerance prescription")
    axis = (np.arange(nrd) + .5) * (2. / nrd) - 1.
    x, y = np.meshgrid(axis, axis)
    disk = x*x + y*y < 1.
    x, y = x[disk], y[disk]
    chunk = max(1, 65536 // max(1, len(p.variables)))
    if isinstance(p.system.packed().P, tuple):
        from rtc.kernel import PARALLEL_MIN_RAYS

        # numba 的并行包装器不能传递内含系数池与偏移表的嵌套元组。
        chunk = min(chunk, PARALLEL_MIN_RAYS - 2)
    blocks = []
    for field in range(1, len(lens.fields) + 1):
        hx, hy = field_xy(p.system, field)
        key = wave, hx, hy
        parts = []
        for start in range(0, x.size, chunk):
            px, py = np.r_[0., x[start:start + chunk]], np.r_[0., y[start:start + chunk]]
            samples = px, py, np.full_like(px, hx), np.full_like(py, hy)
            segment = Segment(0, 0, {}, {key: {"rays": slice(0, len(px)), "index": {}}}, {key}, {wave: samples})
            entry = p.batch(segment)[0][key]
            if "opd" not in entry:
                raise NotImplementedError("ASBL needs derivatives of the exit reference sphere")
            if not entry["ok"].all():
                raise ValueError("a tolerance wavefront ray failed")
            parts.append(entry["opd"][1:])
        opd = np.concatenate(parts)
        opd = opd - opd.mean(axis=0)
        blocks.append((opd.real[:, 0], tangent(opd) @ matrix))
    return entries, controls, blocks


def as_built(backend, nrd, wave, field, *, sab=False):
    """ASBL 单位为波。SABR 为波前方差均值加两倍标准差，平方后给出 SAB 评价贡献。"""
    lens = backend._lens_view()
    wave = wave or lens.primary_wave
    if not 1 <= wave <= len(lens.active_wavelengths) or int(field) != field or not 0 <= field <= len(lens.fields):
        raise ValueError("invalid ASBL wavelength or field")
    entries, controls, blocks = wavefront_sensitivities(backend, nrd or 32, wave)
    families = []
    if sab:
        for _, r, _, _ in entries:
            if r.op not in ("TCUR", "TRAD", "TFRN", "TCON", "TIND", "TABB", "TTHI", "TSDX", "TSDY"):
                raise NotImplementedError(f"SABR cross terms for {r.op} have not been measured")
            families.append(r.op if r.op in ("TSDX", "TSDY") else "axial")
        if any(f != "axial" for f in families):
            axis = (np.arange(nrd or 32) + .5) * (2. / (nrd or 32)) - 1.
            x, y = np.meshgrid(axis, axis)
            disk = x*x + y*y < 1.
            tilts = np.column_stack((x[disk], y[disk]))
            blocks = [(w - tilts @ np.linalg.lstsq(tilts, w, rcond=None)[0],
                       d - tilts @ np.linalg.lstsq(tilts, d, rcond=None)[0]) for w, d in blocks]
    weights = np.array([f[2] for f in lens.fields])
    if (weights < 0).any() or weights.sum() <= 0:
        raise ValueError("ASBL requires positive total field weight")
    widths = np.array([r.maximum - r.minimum for _, r, _, _ in entries])
    centers = np.array([.5 * (r.maximum + r.minimum) for _, r, _, _ in entries])
    nt = len(entries)
    if controls:
        joined = np.vstack([np.sqrt(w) * d for w, (_, d) in zip(weights, blocks)])
        compensation = np.linalg.lstsq(joined[:, nt:], -joined[:, :nt], rcond=None)[0]
        offset = compensation @ centers
        extent = abs(compensation) @ (widths / 2)
        for i, control in enumerate(controls):
            if (control.minimum or control.maximum) and (
                    offset[i] - extent[i] < control.minimum or offset[i] + extent[i] > control.maximum):
                raise NotImplementedError("linear compensation would exceed a tolerance compensator's travel")
    variances = []
    for nominal, d in blocks:
        slopes = d[:, :nt] + d[:, nt:] @ compensation if controls else d
        if sab:
            from rtc.tolerance.desens import sab_variance

            w = nominal + slopes @ centers
            excursions = slopes * (widths / 2)
            diagonal = np.mean(excursions**2, axis=0)
            linear = 2 * w @ excursions / len(w)
            i, j = np.triu_indices(nt, 1)
            classes = np.asarray(families)
            cross = np.where(classes[i] == classes[j], 2 * np.sqrt(diagonal[i] * diagonal[j]), 0.)
            variances.append(sab_variance(np.mean(w**2), diagonal, linear, cross)**2)
        else:
            variances.append(np.mean((slopes @ centers)**2 + np.sum((slopes * widths)**2, axis=1) / 12))
    variance = variances[int(field) - 1] if field else np.average(variances, weights=weights)
    return float(np.sqrt(variance))
