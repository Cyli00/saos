from dataclasses import dataclass
import math

import numpy as np
from scipy.special import ndtr, ndtri

from .. import kernel
from ..analysis.sampling import field_xy
from ..material.types import Model
from . import engine
from .criteria import Criterion, RayFailure, _pupil as _crit_pupil

_MC_OP = {"TRAD": 0, "TCUR": 1, "TCON": 2, "TTHI": 3, "TIND": 4, "TABB": 5, "TPAR": 6, "TSDI": 7}
_MC_CRIT = {"wavefront": 0, "spot": 1, "spot_x": 2, "spot_y": 3}
_MC_AP = {"EPD": 0, "FNO": 1, "FLOA": 2}


def _try_native_mc(lens, entries, criterion, compensation, deviations, nominal_focus_err):
    native = kernel._NATIVE
    if native is None or compensation not in ("none", "paraxial"):
        return None
    if criterion.kind not in _MC_CRIT or lens.units.upper() != "MM":
        return None
    if lens.num_configs != 1 or lens.field_type != "ANGLE" or lens.aperture_type not in _MC_AP:
        return None
    if lens.ray_aiming != 0 or lens.afocal_unit or np.any(lens.vignetting) or lens.apodization != "Uniform":
        return None
    if any(s.solves or s.has_pose for s in lens.surfaces):
        return None
    if any(s.type.upper() not in ("STANDARD", "EVENASPH") for s in lens.surfaces):
        return None
    source = criterion._source(lens)
    view = source.lens_view()
    primary = source.system(view.primary_wave)
    if primary.has_pose or any(it.reflect for it in primary.items) or primary.stop is None:
        return None
    items = primary.items
    surf_to_item = {it.index: k for k, it in enumerate(items)}
    tol_spec = []
    for _, row, _, _ in entries:
        if row.op not in _MC_OP:
            return None
        op_id = _MC_OP[row.op]
        if row.int1 not in surf_to_item:
            return None
        s1 = surf_to_item[row.int1]
        if row.op == "TRAD":
            if row.int2 not in (0, 1):
                return None
            tol_spec.append((op_id, s1, -1, row.int2))
        elif row.op == "TTHI":
            s2 = surf_to_item.get(row.int2, -1) if row.int2 != 0 else -1
            if row.int2 != 0 and s2 < 0:
                return None
            tol_spec.append((op_id, s1, s2, 0))
        elif row.op in ("TIND", "TABB"):
            if not isinstance(items[s1].surface.material, Model):
                return None
            tol_spec.append((op_id, s1, -1, 0))
        elif row.op == "TPAR":
            if not 1 <= row.int2 <= 8 or items[s1].type != "EVENASPH":
                return None
            tol_spec.append((op_id, s1, -1, row.int2))
        else:
            tol_spec.append((op_id, s1, -1, 0))

    W = len(view.active_wavelengths)
    systems = [source.system(w) for w in range(1, W + 1)]
    packed = primary.packed()
    if isinstance(packed.P, tuple):
        return None
    weights = np.array([w for _, _, w in view.fields], dtype=np.float64)
    if min(weights) < 0 or sum(weights) <= 0:
        return None
    field_fw = weights / sum(weights)
    sx, sy = primary._field_scale()
    field_dir = []
    for i in range(1, len(view.fields) + 1):
        hx, hy = field_xy(primary, i)
        fx = math.tan(math.radians(hx * sx))
        fy = math.tan(math.radians(hy * sy))
        inv = 1.0 / math.sqrt(fx * fx + fy * fy + 1.0)
        field_dir.extend((fx * inv, fy * inv, inv))
    pup_x, pup_y, pup_w = _crit_pupil(criterion.sampling)
    wave_um = np.array([w for w, _ in view.active_wavelengths], dtype=np.float64)
    wave_weight = np.array([wt for _, wt in view.active_wavelengths], dtype=np.float64)
    spec = {
        "runs": int(deviations.shape[0]),
        "n_tols": len(tol_spec),
        "S": len(items),
        "W": W,
        "F": len(view.fields),
        "primary_wave": view.primary_wave - 1,
        "stop_idx": int(primary.stop),
        "ap_type": _MC_AP[view.aperture_type],
        "ap_value": float(view.aperture_value),
        "crit_kind": _MC_CRIT[criterion.kind],
        "comp_paraxial": 1 if compensation == "paraxial" else 0,
        "nominal_focus_err": float(nominal_focus_err or 0.0),
        "field_max": float(max((math.hypot(x, y) for x, y, _ in view.fields), default=0.0)),
        "wave_um": np.ascontiguousarray(wave_um, dtype=np.float64),
        "wave_mm": np.ascontiguousarray(wave_um * 1e-3, dtype=np.float64),
        "wave_weight": np.ascontiguousarray(wave_weight, dtype=np.float64),
        "n0": np.ascontiguousarray([s.n_before(0) for s in systems], dtype=np.float64),
        "mode": np.ascontiguousarray(packed.mode, dtype=np.int64),
        "base_P": np.ascontiguousarray(packed.P, dtype=np.float64),
        "base_AP": np.ascontiguousarray(packed.AP, dtype=np.float64),
        "base_thick": np.ascontiguousarray([it.thickness for it in items], dtype=np.float64),
        "base_semi": np.ascontiguousarray([it.semi for it in items], dtype=np.float64),
        "mirror": np.ascontiguousarray(packed.mirror, dtype=np.uint8),
        "sign": np.ascontiguousarray(packed.sign, dtype=np.float64),
        "index": np.ascontiguousarray(packed.index, dtype=np.int64),
        "base_nafter": np.ascontiguousarray([[it.n_after for it in s.items] for s in systems], dtype=np.float64),
        "is_model": np.ascontiguousarray([1 if isinstance(it.surface.material, Model) else 0 for it in items], dtype=np.uint8),
        "base_nd": np.ascontiguousarray([it.surface.material.nd if isinstance(it.surface.material, Model) else 1.0 for it in items], dtype=np.float64),
        "base_vd": np.ascontiguousarray([it.surface.material.vd if isinstance(it.surface.material, Model) else 0.0 for it in items], dtype=np.float64),
        "base_dpgf": np.ascontiguousarray([it.surface.material.dpgf if isinstance(it.surface.material, Model) else 0.0 for it in items], dtype=np.float64),
        "tol_spec": np.ascontiguousarray(tol_spec, dtype=np.int64) if tol_spec else np.empty((0, 4), dtype=np.int64),
        "deviations": np.ascontiguousarray(deviations, dtype=np.float64),
        "field_fw": np.ascontiguousarray(field_fw, dtype=np.float64),
        "field_dir": np.ascontiguousarray(field_dir, dtype=np.float64),
        "n_pupil": len(pup_x),
        "pup_x": np.ascontiguousarray(pup_x, dtype=np.float64),
        "pup_y": np.ascontiguousarray(pup_y, dtype=np.float64),
        "pup_w": np.ascontiguousarray(pup_w, dtype=np.float64),
    }
    return native.mc_batch(spec)


@dataclass(frozen=True)
class Statistics:
    traceable: int
    mean: float
    population_sd: float
    sample_sd: float
    best_trial: int
    worst_trial: int
    percentiles: dict


def statistics(values, *, higher_is_better=False):
    values = np.asarray(values, dtype=float)
    if values.ndim != 1:
        raise ValueError("expected a vector of trial values")
    indices = np.flatnonzero(np.isfinite(values))
    if not indices.size:
        return None
    data = values[indices]
    ordered = np.sort(data)
    n = len(data)
    levels = (90, 80, 50, 20, 10) if n >= 10 else ()
    if n >= 500:
        levels = (98, *levels, 2)
    fractions = {}
    for level in levels:
        k = n * (100 - level if higher_is_better else level) // 100
        fractions[level] = float((ordered[k-1] + ordered[k]) / 2)
    best, worst = (np.argmax, np.argmin) if higher_is_better else (np.argmin, np.argmax)
    return Statistics(n, float(data.mean()), float(data.std()), float(data.std(ddof=1)) if n > 1 else 0.,
                      int(indices[best(data)])+1, int(indices[worst(data)])+1, fractions)


def _draw(rng, minimum, maximum, distribution, sigma, size=None):
    u = rng.random(size)
    if distribution == "normal":
        x = ndtri(ndtr(-sigma) + u*(ndtr(sigma)-ndtr(-sigma))) / sigma
    elif distribution == "uniform":
        x = 2*u - 1.
    elif distribution == "parabolic":
        x = np.cbrt(2*u - 1.)
    else:
        raise NotImplementedError(f"unsupported Monte Carlo distribution {distribution!r}")
    return (minimum + maximum)/2 + x*(maximum - minimum)/2


@dataclass(frozen=True)
class MonteCarlo:

    nominal: float
    row_indices: tuple
    deviations: np.ndarray
    values: np.ndarray
    compensators: np.ndarray
    coefficients: dict
    statistics: Statistics | None


def monte_carlo(lens, runs, *, rows=None, criterion=None, compensation="paraxial", distribution="normal",
                sigma=2., seed=None, cycles=5):
    if not isinstance(runs, int) or isinstance(runs, bool) or runs < 1:
        raise ValueError("runs must be a positive integer")
    if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool) or seed < 0):
        raise ValueError("seed must be a non-negative integer")
    if distribution not in ("normal", "uniform", "parabolic") or not math.isfinite(sigma) or not 0 < sigma <= 10:
        raise ValueError("invalid Monte Carlo distribution or normal truncation")
    criterion = criterion or Criterion()
    table = list(lens.tolerances if rows is None else rows)
    entries, controls = engine.plan(lens, table)
    settings = dict(criterion=criterion, compensation=compensation, controls=controls, cycles=cycles, absolute_compensators=True)
    if compensation == "paraxial":
        settings["reference"] = engine.focus_error(lens)
    reset = [(i, r.int1) for i, r in enumerate(table) if r.op == "SEED" and not r.ignored]
    if any(s < 0 for _, s in reset):
        raise ValueError("SEED must be non-negative")
    coefficients = {}
    for index, row, _, _ in entries:
        if row.op in ("TEXI", "TEZI"):
            if not 2 <= row.int3 <= row.int2 <= (37 if row.op == "TEXI" else 231):
                raise ValueError("invalid Zernike term range")
            coefficients[index] = np.empty((runs, row.int2 - row.int3 + 1))

    can_vec = (not reset and not coefficients
               and not any(r.op in ("TIRR", "TRLR", "TSDR", "TEDR", "TARR", "TRLX", "TRLY") for _, r, _, _ in entries))
    if can_vec:
        for _, _, _, row_distribution in entries:
            kind, width = row_distribution or (distribution, sigma)
            if kind == "normal" and width <= 0:
                raise ValueError("STAT normal truncation must be positive")
        base_rng = np.random.default_rng(seed)
        u_mat = base_rng.random((runs, len(entries)))
        deviations = np.empty((runs, len(entries)))
        for col, (_, row, _, row_distribution) in enumerate(entries):
            kind, width = row_distribution or (distribution, sigma)
            u = u_mat[:, col]
            if kind == "normal":
                x = ndtri(ndtr(-width) + u * (ndtr(width) - ndtr(-width))) / width
            elif kind == "uniform":
                x = 2.0 * u - 1.0
            elif kind == "parabolic":
                x = np.cbrt(2.0 * u - 1.0)
            else:
                raise NotImplementedError(f"unsupported Monte Carlo distribution {kind!r}")
            deviations[:, col] = (row.minimum + row.maximum) / 2.0 + x * (row.maximum - row.minimum) / 2.0
        dev_with_nom = np.vstack((np.zeros((1, len(entries))), deviations))
        native_res = _try_native_mc(lens, entries, criterion, compensation, dev_with_nom, settings.get("reference"))
        if native_res is not None and math.isfinite(float(native_res[0][0])):
            vals_all, comp_all = native_res
            nominal = float(vals_all[0])
            values = np.array(vals_all[1:], dtype=float)
            n_comp = 1 if compensation == "paraxial" else 0
            compensators = np.full((runs, n_comp), np.nan)
            if comp_all is not None and n_comp == 1:
                compensators[:, 0] = comp_all[1:]
            return MonteCarlo(nominal, tuple(i for i, *_ in entries), deviations, values, compensators, coefficients,
                              statistics(values, higher_is_better=criterion.higher_is_better))

    nominal, shifts, settings["optimized_nominal"] = engine.evaluate(lens, **settings)
    deviations = np.empty((runs, len(entries)))
    values = np.full(runs, np.nan)
    compensators = np.full((runs, len(shifts)), np.nan)
    base_rng = np.random.default_rng(seed)
    all_changes = []
    for trial in range(runs):
        rng = base_rng
        next_reset = 0
        changes = []
        for col, (index, row, wave, row_distribution) in enumerate(entries):
            while next_reset < len(reset) and reset[next_reset][0] < index:
                row_seed = reset[next_reset][1]
                rng = np.random.default_rng(row_seed + trial if row_seed else None)
                next_reset += 1
            kind, width = row_distribution or (distribution, sigma)
            if kind == "normal" and width <= 0:
                raise ValueError("STAT normal truncation must be positive")
            if index in coefficients:
                draws = _draw(rng, -1., 1., kind, width, coefficients[index].shape[1])
                value = abs(row.maximum)
                if row.op == "TEXI":
                    value *= wave * .0005 / math.sqrt(len(draws))
                    draws *= value
                else:
                    draws *= value / np.linalg.norm(draws)
                coefficients[index][trial] = draws
                changes.append((row, value, wave, draws))
            else:
                value = _draw(rng, row.minimum, row.maximum, kind, width)
                if row.op in ("TIRR", "TRLR", "TSDR", "TEDR", "TARR"):
                    changes.append((row, value, wave, rng.uniform(0., 360.)))
                elif row.op in ("TRLX", "TRLY"):
                    changes.append((row, value, wave, 0.))
                else:
                    changes.append((row, value, wave))
            deviations[trial, col] = value
        all_changes.append(changes)
    native_res = None if coefficients else _try_native_mc(lens, entries, criterion, compensation, deviations, settings.get("reference"))
    if native_res is not None:
        vals, comp = native_res
        values[:] = vals
        if comp is not None and compensators.shape[1] == 1:
            compensators[:, 0] = comp
    else:
        for trial, changes in enumerate(all_changes):
            try:
                value, shifts, _ = engine.evaluate(lens, changes, monte_carlo=True, **settings)
            except RayFailure:
                continue
            values[trial], compensators[trial] = value, shifts
    return MonteCarlo(nominal, tuple(i for i, *_ in entries), deviations, values, compensators, coefficients,
                      statistics(values, higher_is_better=criterion.higher_is_better))
