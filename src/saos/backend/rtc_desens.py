"""用评价函数的波前切向估计独立均匀制造偏差引起的 RMS 波前变化。"""

from types import SimpleNamespace

import numpy as np

from rtc.analysis.sampling import field_xy
from rtc.material.types import Catalog, Model
from rtc.tolerance.engine import plan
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
    if op == "TRAD":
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
    x, y = np.r_[0., x[disk]], np.r_[0., y[disk]]
    blocks = []
    for field in range(1, len(lens.fields) + 1):
        hx, hy = field_xy(p.system, field)
        key = wave, hx, hy
        samples = (x, y, np.full_like(x, hx), np.full_like(y, hy))
        segment = Segment(0, 0, {}, {key: {"rays": slice(0, len(x)), "index": {}}}, {key}, {wave: samples})
        entry = p.batch(segment)[0][key]
        if "opd" not in entry:
            raise NotImplementedError("ASBL needs derivatives of the exit reference sphere")
        if not entry["ok"].all():
            raise ValueError("a tolerance wavefront ray failed")
        opd = entry["opd"][1:]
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
    if sab and any(r.op not in ("TCUR", "TRAD", "TFRN", "TCON", "TIND", "TABB", "TTHI") for _, r, _, _ in entries):
        raise NotImplementedError("SABR cross terms require centered tolerances")
    weights = np.array([f[2] for f in lens.fields])
    if (weights < 0).any() or weights.sum() <= 0:
        raise ValueError("ASBL requires positive total field weight")
    widths = np.array([r.maximum - r.minimum for _, r, _, _ in entries])
    centers = np.array([.5 * (r.maximum + r.minimum) for _, r, _, _ in entries])
    nt = len(entries)
    if controls:
        if any(c.minimum or c.maximum for c in controls):
            raise NotImplementedError("ASBL requires unbounded linear compensators")
        joined = np.vstack([np.sqrt(w) * d for w, (_, d) in zip(weights, blocks)])
        compensation = np.linalg.lstsq(joined[:, nt:], -joined[:, :nt], rcond=None)[0]
    variances = []
    for nominal, d in blocks:
        slopes = d[:, :nt] + d[:, nt:] @ compensation if controls else d
        if sab:
            from rtc.tolerance.desens import sab_variance

            variances.append(sab_variance(nominal + slopes @ centers, slopes * (widths / 2))**2)
        else:
            variances.append(np.mean((slopes @ centers)**2 + np.sum((slopes * widths)**2, axis=1) / 12))
    variance = variances[int(field) - 1] if field else np.average(variances, weights=weights)
    return float(np.sqrt(variance))
