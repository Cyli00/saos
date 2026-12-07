from __future__ import annotations

import math
from typing import Any

import numpy as np

from rtc import kernel, lens_data
from rtc.analysis.rms import _pupil as rms_pupil
from rtc.material.types import Model
from rtc.sizing import NON_ROTATIONAL_GRIN, NON_ROTATIONAL_TYPES
from saos.backend import rtc_merit

_NATIVE = kernel._NATIVE

_V_KIND = {"curvature": 0, "thickness": 1, "conic": 2, "semi_diameter": 4, "nd": 5, "vd": 6}
_SOLVE_KIND = {
    "MarginalRayHeight": 0,
    "ChiefRayHeight": 1,
    "FNumber": 2,
    "SurfacePickup": 3,
    "Position": 4,
    "Compensator": 5,
}
_COL_ID = {"radius": 0, "curvature": 0, "thickness": 1, "conic": 2}
_AP_ID = {"EPD": 0, "FNO": 1, "FLOA": 2}

_OP_ID = {
    "BLNK": 0, "DMFS": 0, "USYM": 0, "OOFF": 0,
    "TRAC": 1, "TRCX": 2, "TRCY": 3, "TRAR": 4, "TRAX": 5, "TRAY": 6, "TRAD": 7, "TRAE": 8,
    "ANAC": 9, "ANCX": 10, "ANCY": 11, "ANAR": 12, "ANAX": 13, "ANAY": 14,
    "OPDC": 15, "OPDM": 16, "OPDX": 17,
    "EFFL": 18, "ISFN": 20, "TOTR": 21, "TTHI": 22, "EPDI": 23, "ENPP": 24,
    "CTVA": 25, "CVVA": 26, "COVA": 27, "PMVA": 28,
    "RWCE": 35, "RWCH": 36,
}

_BOUND_CENTER_OPS = {"CTGT", "CTLT", "MNCT", "MXCT", "MNCG", "MXCG", "MNCA", "MXCA"}
_BOUND_EDGE_OPS = {"MNET", "MXET", "MNEG", "MXEG", "MNEA", "MXEA"}
_BOUND_CURV_OPS = {"CVGT", "CVLT", "MNCV", "MXCV"}
_BOUND_CONIC_OPS = {"COGT", "COLT"}
_BOUND_PARAM_OPS = {"PMGT", "PMLT"}
_BOUND_OP_OPS = {"OPGT", "OPLT"}
_ALL_BOUND_OPS = _BOUND_CENTER_OPS | _BOUND_EDGE_OPS | _BOUND_CURV_OPS | _BOUND_CONIC_OPS | _BOUND_PARAM_OPS | _BOUND_OP_OPS


class FastOpt:
    def __init__(self, capsule, scale: np.ndarray, labels: list[str], n_r: int, n_g: int, n_rows: int, spec: dict[str, Any]):
        self._cap = capsule
        self.scale = scale
        self.labels = labels
        self.n_r = n_r
        self.n_g = n_g
        self.n_rows = n_rows
        self._spec = spec

    def clone(self) -> "FastOpt":
        return FastOpt(_NATIVE.fast_opt_create(self._spec), self.scale, self.labels, self.n_r, self.n_g, self.n_rows, self._spec)

    def measure(self, x: np.ndarray, *, want_vals: bool = False):
        x_c = np.ascontiguousarray(x, dtype=np.float64)
        return _NATIVE.fast_opt_measure(self._cap, x_c, 1 if want_vals else 0)

    def jacobian(self, x: np.ndarray):
        x_c = np.ascontiguousarray(x, dtype=np.float64)
        return _NATIVE.fast_opt_jacobian(self._cap, x_c)

    @classmethod
    def try_compile(cls, problem) -> "FastOpt | None":
        if _NATIVE is None:
            return None
        backend = problem.backend
        lens = backend.lens
        if lens is None or lens.num_configs != 1 or not lens.plain_configurations:
            return None
        if lens.field_type != "ANGLE" or lens.aperture_type not in _AP_ID or lens.ray_aiming != 0:
            return None
        if lens.units.upper() != "MM":
            return None
        if lens.afocal_unit or np.any(lens.vignetting):
            return None
        if lens.apodization not in ("", "Uniform") and lens.apodization_factor != 0:
            return None
        if problem.evaluator.stateful or problem.evaluator.controls or len(problem.evaluator.segments) != 1:
            return None

        W = len(lens.active_wavelengths)
        if W == 0 or W > 32:
            return None
        primary_wave = lens.primary_wave - 1
        primary = backend._system(lens.primary_wave)
        if primary.has_pose or primary.finite_object or primary.stop is None:
            return None

        items = primary.items
        S = len(items)
        if S < 2 or S > 250:
            return None
        if lens.aperture_type == "FLOA" and not items[primary.stop].surface.semi_fixed:
            return None
        packed = primary.packed()
        if isinstance(packed.P, tuple) or packed.profiles is not None:
            return None
        if not np.all(packed.mode <= kernel.ASPHERE):
            return None
        if any(it.type in ("PARAXIAL", "PARAX_XY", "COORDBRK") for it in items):
            return None
        if any(it.reflect for it in items):
            return None
        types = {s.type.upper() for s in lens.surfaces}
        if (types & NON_ROTATIONAL_GRIN) or not types.isdisjoint(NON_ROTATIONAL_TYPES):
            return None

        sdma_parts = lens.raw.get("SDMA", "SDMA 0 1 0").split()[1:]
        if len(sdma_parts) != 3:
            return None
        sdma_percent, sdma_fast, sdma_margin = map(float, sdma_parts)
        if sdma_fast != 1.0:
            return None

        surf_to_item = {it.index: k for k, it in enumerate(items)}

        vars_i = []
        for key in problem.keys:
            if key.startswith("config."):
                return None
            s_str, name = key.split(".", 1)
            s_idx = int(s_str)
            if s_idx not in surf_to_item:
                return None
            k = surf_to_item[s_idx]
            if name in _V_KIND:
                kind = _V_KIND[name]
                if kind in (5, 6) and not isinstance(items[k].surface.material, Model):
                    return None
                vars_i.append((k, kind, 0))
            elif name.startswith("par"):
                p = int(name[3:])
                if not 1 <= p <= 8 or items[k].type != "EVENASPH":
                    return None
                vars_i.append((k, 3, p))
            else:
                return None
        V = len(vars_i)
        if V == 0 or V > 200:
            return None

        solves_i = []
        solves_f = []
        for it in items:
            s = it.surface
            for col, sv in s.solves.items():
                if col == "material":
                    return None
                if sv.kind not in _SOLVE_KIND:
                    return None
                if sv.kind in ("MarginalRayHeight", "ChiefRayHeight") and sv.zone != 0:
                    return None
                if col.startswith("par"):
                    col_id, par = 3, int(col[3:])
                    if not 1 <= par <= 8:
                        return None
                elif col in _COL_ID:
                    col_id, par = _COL_ID[col], 0
                else:
                    return None
                ref_surf = surf_to_item.get(sv.reference, -1) if getattr(sv, "reference", None) else -1
                if sv.kind in ("SurfacePickup", "Position", "Compensator") and ref_surf < 0:
                    return None
                ref_col = col_id
                if sv.kind == "SurfacePickup" and getattr(sv, "source", 0):
                    return None
                solves_i.append((surf_to_item[s.index], _SOLVE_KIND[sv.kind], col_id, par, ref_surf, ref_col))
                solves_f.append((float(getattr(sv, "value", 0.0) or 0.0),
                                 float(getattr(sv, "scale", 1.0) or 1.0),
                                 float(getattr(sv, "offset", 0.0) or 0.0)))

        rows = problem.rows
        seg = problem.evaluator.segments[0]
        sx, sy = primary._field_scale()

        def field_dir(hx: float, hy: float):
            fx = math.tan(math.radians(hx * sx))
            fy = math.tan(math.radians(hy * sy))
            inv = 1.0 / math.sqrt(fx * fx + fy * fy + 1.0)
            return fx, fy, fx * inv, fy * inv, inv

        wanted: dict[tuple[int, float, float], dict[tuple[float, float], int]] = {}
        wavefront_keys: set[tuple[int, float, float]] = set()
        for key, pupil in seg.pupils.items():
            wanted[key] = dict(pupil["index"])
        wavefront_keys |= set(seg.wavefront)

        for (_, hx, hy) in list(wanted.keys()):
            wanted.setdefault((lens.primary_wave, hx, hy), {(0.0, 0.0): 0})

        any_unfixed_semi = any(not it.surface.semi_fixed for it in items)
        needs_auto_semi = any((not it.surface.semi_fixed and it.surface.aperture_code == 10) for it in items)
        rw_info: dict[int, tuple[list[tuple[int, float, float, float, float]], bool]] = {}

        for k, r in enumerate(rows):
            op = r.type
            if op in _OP_ID:
                if op in ("RWCE", "RWCH"):
                    n_rings, wave_arg = r.int1, r.int2
                    if not 1 <= n_rings <= 20:
                        return None
                    if wave_arg and wave_arg != lens.primary_wave:
                        return None
                    if any(it.surface.aperture_code != 0 for it in items):
                        return None
                    hx, hy = float(r.data[0]), float(r.data[1])
                    px_r, py_r, pw_r = rms_pupil(n_rings, True)
                    w_list = [wave_arg] if wave_arg else list(range(1, W + 1))
                    mems_rw = []
                    wanted.setdefault((lens.primary_wave, hx, hy), {(0.0, 0.0): 0})
                    for wn in w_list:
                        sw = 1.0 if wave_arg else lens.active_wavelengths[wn - 1][1]
                        if sw <= 0:
                            continue
                        key = (wn, hx, hy)
                        pts = wanted.setdefault(key, {(0.0, 0.0): 0})
                        wavefront_keys.add(key)
                        for pxi, pyi, pwi in zip(px_r, py_r, pw_r):
                            pt = (float(pxi), float(pyi))
                            if pt not in pts:
                                pts[pt] = len(pts)
                            mems_rw.append((wn, hx, hy, pt[0], pt[1], float(pwi * sw)))
                    rw_info[k] = (mems_rw, op == "RWCE")
                elif op in ("CTVA", "CVVA", "COVA", "PMVA"):
                    if r.int1 not in surf_to_item:
                        return None
                    if op == "PMVA" and (not 1 <= r.int2 <= 8 or items[surf_to_item[r.int1]].type != "EVENASPH"):
                        return None
                elif op == "TTHI":
                    if r.int1 not in surf_to_item or r.int2 not in surf_to_item:
                        return None
                elif op == "EFFL":
                    if r.int1 != 0:
                        return None
            elif op in _ALL_BOUND_OPS:
                if op in _BOUND_EDGE_OPS:
                    if any_unfixed_semi:
                        needs_auto_semi = True
                elif op in _BOUND_PARAM_OPS:
                    if r.int1 not in surf_to_item or not 1 <= r.int2 <= 8 or items[surf_to_item[r.int1]].type != "EVENASPH":
                        return None
                elif op in _BOUND_CURV_OPS or op in _BOUND_CONIC_OPS or op in ("CTGT", "CTLT"):
                    if op in ("MNCV", "MXCV"):
                        if r.int1 not in surf_to_item or r.int2 not in surf_to_item:
                            return None
                    elif r.int1 not in surf_to_item:
                        return None
                elif op in _BOUND_OP_OPS:
                    if not 1 <= r.int1 <= k:
                        return None
            else:
                return None

        pf_keys = list(wanted.keys())
        pf_index = {key: i for i, key in enumerate(pf_keys)}
        batch_rays: list[list[tuple[float, float, float, float, float, float, float]]] = [[] for _ in range(W)]
        pf_local_starts = []
        for key in pf_keys:
            w0 = key[0] - 1
            pts = wanted[key]
            fx, fy, dx, dy, dz = field_dir(key[1], key[2])
            pf_local_starts.append((w0, len(batch_rays[w0]), len(pts), fx, fy, dx, dy, dz))
            for px, py in pts:
                batch_rays[w0].append((px, py, key[1], key[2], dx, dy, dz))

        batch_n = [len(b) for b in batch_rays]
        offsets = [0]
        for n_w in batch_n:
            offsets.append(offsets[-1] + n_w)

        b_px, b_py, b_hx, b_hy, b_dir = [], [], [], [], []
        for w0 in range(W):
            for px, py, hx, hy, dx, dy, dz in batch_rays[w0]:
                b_px.append(px); b_py.append(py); b_hx.append(hx); b_hy.append(hy)
                b_dir.extend((dx, dy, dz))

        pf_i, pf_f = [], []
        for idx_p, key in enumerate(pf_keys):
            w0, lstart, lcnt, fx, fy, dx, dy, dz = pf_local_starts[idx_p]
            p_pf = pf_index[(lens.primary_wave, key[1], key[2])]
            pf_i.append((w0, offsets[w0] + lstart, lcnt, p_pf, 1 if key in wavefront_keys else 0))
            pf_f.append((key[1], key[2], fx, fy, dx, dy, dz))

        grp_map: dict[tuple[str, int], int] = {}
        grps_i = []
        mems_i = []
        mems_f = []

        for k, r in enumerate(rows):
            if r.type in rtc_merit.GROUP_ABERRATIONS:
                group = seg.groups[k]
                gkey = (r.type, group[0])
                if gkey not in grp_map:
                    g_id = len(grps_i)
                    grp_map[gkey] = g_id
                    if r.type in rtc_merit.SPOT_GROUPS:
                        g_kind = 1 if r.type.startswith("AN") else 0
                    elif r.type == "OPDM":
                        g_kind = 2
                    else:
                        g_kind = 3
                    px_g = np.array([rows[m].data[2] for m in group])
                    mirrored = bool(px_g.any()) and bool((px_g >= 0).all() or (px_g <= 0).all())
                    if r.type in rtc_merit.ANGULAR_GROUPS:
                        mirrored = rows[group[0]].data[0] == 0.0
                    axial = rows[group[0]].data[:2] == [0.0, 0.0]
                    m_start = len(mems_i)
                    for m in group:
                        rm = rows[m]
                        key = (rm.int2 or lens.primary_wave, float(rm.params[2]), float(rm.params[3]))
                        pfi = pf_index[key]
                        lray = wanted[key][(float(rm.params[4]), float(rm.params[5]))]
                        mems_i.append((pfi, lray, key[0] - 1))
                        mems_f.append(max(rm.weight, 0.0))
                    grps_i.append((g_kind, int(mirrored), int(axial), m_start, len(mems_i) - m_start))
            elif k in rw_info:
                mems_rw, is_ce = rw_info[k]
                g_id = len(grps_i)
                grp_map[("RW", k)] = g_id
                m_start = len(mems_i)
                for wn, hx, hy, px, py, wt in mems_rw:
                    key = (wn, hx, hy)
                    pfi = pf_index[key]
                    lray = wanted[key][(px, py)]
                    mems_i.append((pfi, lray, wn - 1))
                    mems_f.append(wt)
                grps_i.append((3 if is_ce else 4, 0, 0, m_start, len(mems_i) - m_start))

        rows_i = []
        rows_f = []
        bounds_i = []
        bounds_f = []
        scales = []
        labels = []
        r_count = 0
        total_weight = 0.0

        for k, r in enumerate(rows):
            op = r.type
            if op in rtc_merit.INERT:
                rows_i.append((0, 0, 0, -1, 0, -1, 0, 0, -1, 0, 0))
                rows_f.append((0.0, 0.0, 0.0))
                continue

            if r.weight > 0:
                total_weight += r.weight

            if op in _ALL_BOUND_OPS:
                _, direction_str = rtc_merit.BOUNDARY[op]
                bdir = 1 if direction_str == ">" else -1
                b_start = len(bounds_i)
                b_scale = max(abs(r.target), 1e-3)
                if op in ("CTGT", "CTLT"):
                    b_op = 29
                    if r.weight > 0:
                        bounds_i.append((k, surf_to_item[r.int1], -1, 0, 0, bdir, 0))
                        bounds_f.append((r.target, b_scale, 0.0))
                        scales.append(b_scale)
                        labels.append(f"row {k + 1} {op} surface {r.int1}")
                elif op in ("CVGT", "CVLT"):
                    b_op = 31
                    if r.weight > 0:
                        bounds_i.append((k, surf_to_item[r.int1], -1, 2, 0, bdir, 0))
                        bounds_f.append((r.target, b_scale, 0.0))
                        scales.append(b_scale)
                        labels.append(f"row {k + 1} {op} surface {r.int1}")
                elif op in ("COGT", "COLT"):
                    b_op = 32
                    if r.weight > 0:
                        bounds_i.append((k, surf_to_item[r.int1], -1, 3, 0, bdir, 0))
                        bounds_f.append((r.target, b_scale, 0.0))
                        scales.append(b_scale)
                        labels.append(f"row {k + 1} {op} surface {r.int1}")
                elif op in ("PMGT", "PMLT"):
                    b_op = 33
                    if r.weight > 0:
                        bounds_i.append((k, surf_to_item[r.int1], -1, 4, r.int2, bdir, 0))
                        bounds_f.append((r.target, b_scale, 0.0))
                        scales.append(b_scale)
                        labels.append(f"row {k + 1} {op} surface {r.int1}")
                elif op in ("OPGT", "OPLT"):
                    b_op = 34
                    if r.weight > 0:
                        bounds_i.append((k, r.int1 - 1, -1, 5, 0, bdir, 0))
                        bounds_f.append((r.target, b_scale, 0.0))
                        scales.append(b_scale)
                        labels.append(f"row {k + 1} {op} row {r.int1}")
                else:
                    try:
                        comps = lens_data.components(primary, op, r.int1, r.int2, r.data)
                    except (ValueError, NotImplementedError):
                        return None
                    if op in _BOUND_CENTER_OPS:
                        b_op, b_kind = 29, 0
                    elif op in _BOUND_EDGE_OPS:
                        b_op, b_kind = 30, 1
                    else:
                        b_op, b_kind = 31, 2
                    zone = float(r.data[0]) if b_kind == 1 else 0.0
                    b_mode = int(r.data[1]) if b_kind == 1 else 0
                    if r.weight > 0:
                        for s_idx, _ in comps:
                            if s_idx == 0 or s_idx not in surf_to_item:
                                return None
                            sa = surf_to_item[s_idx]
                            sb = sa + 1 if b_kind == 1 else -1
                            if b_kind == 1 and sb >= S:
                                return None
                            bounds_i.append((k, sa, sb, b_kind, 0, bdir, b_mode))
                            bounds_f.append((r.target, b_scale, zone))
                            scales.append(b_scale)
                            labels.append(f"row {k + 1} {op} surface {s_idx}")
                rows_i.append((b_op, 0, 0, -1, 0, -1, bdir, 0, -1, b_start, len(bounds_i) - b_start))
                rows_f.append((r.target, r.weight, 0.0))
                continue

            op_id = _OP_ID[op]
            r_idx = r_count if r.weight > 0 else -1
            if r.weight > 0:
                r_count += 1
            i1, i2, pfi, lray, gid = r.int1, r.int2, -1, 0, -1
            if op in rtc_merit.ABERRATIONS or op == "TRAD":
                key = (r.int2 or lens.primary_wave, float(r.params[2]), float(r.params[3]))
                pfi = pf_index[key]
                lray = wanted[key][(float(r.params[4]), float(r.params[5]))]
                if op in rtc_merit.GROUP_ABERRATIONS:
                    gid = grp_map[(op, seg.groups[k][0])]
            elif op in ("RWCE", "RWCH"):
                gid = grp_map[("RW", k)]
            elif op in ("CTVA", "CVVA", "COVA", "PMVA"):
                i1 = surf_to_item[r.int1]
            elif op == "TTHI":
                i1, i2 = surf_to_item[r.int1], surf_to_item[r.int2]
            rows_i.append((op_id, i1, i2, pfi, lray, gid, 0, 0, r_idx, 0, 0))
            rows_f.append((r.target, r.weight, 0.0))

        for j, lo_hi in enumerate(problem.bounds):
            if lo_hi is not None:
                lo, hi = lo_hi
                slo, shi = max(abs(lo), 1e-3), max(abs(hi), 1e-3)
                bounds_i.append((-1, j, -1, 6, 0, 1, 0))
                bounds_f.append((lo, slo, 0.0))
                scales.append(slo)
                labels.append("model glass lower bound")
                bounds_i.append((-1, j, -1, 7, 0, -1, 0))
                bounds_f.append((hi, shi, 0.0))
                scales.append(shi)
                labels.append("model glass upper bound")

        xy = np.array([(x, y) for x, y, _ in lens.fields], dtype=np.float64)
        normalized = xy / np.array([sx or 1.0, sy or 1.0])
        length = np.hypot(xy[:, 0], xy[:, 1])
        unit = xy / np.where(length > 0, length, 1.0)[:, None]
        unit[length == 0] = (0.0, 1.0)
        rim_hx = np.repeat(normalized[:, 0], 2)
        rim_hy = np.repeat(normalized[:, 1], 2)
        rim_px = np.stack((unit[:, 0], -unit[:, 0]), axis=1).ravel()
        rim_py = np.stack((unit[:, 1], -unit[:, 1]), axis=1).ravel()
        rim_dir = []
        for hx, hy in zip(rim_hx, rim_hy):
            _, _, dx, dy, dz = field_dir(float(hx), float(hy))
            rim_dir.extend((dx, dy, dz))

        systems = [backend._system(w) for w in range(1, W + 1)]
        base_nafter = np.array([[it.n_after for it in s.items] for s in systems], dtype=np.float64)
        n0 = np.array([s.n_before(0) for s in systems], dtype=np.float64)
        wave_um = np.array([w for w, _ in lens.active_wavelengths], dtype=np.float64)
        wave_weight = np.array([wt for _, wt in lens.active_wavelengths], dtype=np.float64)

        is_model = np.array([isinstance(it.surface.material, Model) for it in items], dtype=np.uint8)
        base_nd = np.array([it.surface.material.nd if isinstance(it.surface.material, Model) else 1.0 for it in items], dtype=np.float64)
        base_vd = np.array([it.surface.material.vd if isinstance(it.surface.material, Model) else 0.0 for it in items], dtype=np.float64)
        base_dpgf = np.array([it.surface.material.dpgf if isinstance(it.surface.material, Model) else 0.0 for it in items], dtype=np.float64)

        spec: dict[str, Any] = {
            "S": S, "W": W, "F": len(lens.fields), "V": V, "N_solves": len(solves_i),
            "primary_wave": primary_wave, "stop_idx": int(primary.stop),
            "ap_type": _AP_ID[lens.aperture_type], "ap_value": float(lens.aperture_value),
            "field_sx": float(sx), "field_sy": float(sy),
            "field_max": float(max((math.hypot(x, y) for x, y, _ in lens.fields), default=0.0)),
            "sdma_percent": sdma_percent, "sdma_margin": sdma_margin,
            "needs_auto_semi": 1 if needs_auto_semi else 0,
            "total_weight": float(total_weight),
            "wave_um": np.ascontiguousarray(wave_um, dtype=np.float64),
            "wave_mm": np.ascontiguousarray(wave_um * 1e-3, dtype=np.float64),
            "wave_weight": np.ascontiguousarray(wave_weight, dtype=np.float64),
            "n0": np.ascontiguousarray(n0, dtype=np.float64),
            "mode": np.ascontiguousarray(packed.mode, dtype=np.int64),
            "base_P": np.ascontiguousarray(packed.P, dtype=np.float64),
            "base_AP": np.ascontiguousarray(packed.AP, dtype=np.float64),
            "base_thick": np.ascontiguousarray([it.thickness for it in items], dtype=np.float64),
            "base_semi": np.ascontiguousarray([it.semi for it in items], dtype=np.float64),
            "base_mech": np.ascontiguousarray([it.surface.mech_semi_diameter for it in items], dtype=np.float64),
            "semi_fixed": np.ascontiguousarray([1 if it.surface.semi_fixed else 0 for it in items], dtype=np.uint8),
            "mech_fixed": np.ascontiguousarray([1 if it.surface.mech_fixed else 0 for it in items], dtype=np.uint8),
            "mirror": np.ascontiguousarray(packed.mirror, dtype=np.uint8),
            "sign": np.ascontiguousarray(packed.sign, dtype=np.float64),
            "index": np.ascontiguousarray(packed.index, dtype=np.int64),
            "base_nafter": np.ascontiguousarray(base_nafter, dtype=np.float64),
            "is_model": np.ascontiguousarray(is_model, dtype=np.uint8),
            "base_nd": np.ascontiguousarray(base_nd, dtype=np.float64),
            "base_vd": np.ascontiguousarray(base_vd, dtype=np.float64),
            "base_dpgf": np.ascontiguousarray(base_dpgf, dtype=np.float64),
            "vars_i": np.ascontiguousarray(vars_i, dtype=np.int64),
            "solves_i": np.ascontiguousarray(solves_i, dtype=np.int64) if solves_i else np.empty((0, 6), dtype=np.int64),
            "solves_f": np.ascontiguousarray(solves_f, dtype=np.float64) if solves_f else np.empty((0, 3), dtype=np.float64),
            "rim_n": len(rim_hx),
            "rim_hx": np.ascontiguousarray(rim_hx, dtype=np.float64),
            "rim_hy": np.ascontiguousarray(rim_hy, dtype=np.float64),
            "rim_px": np.ascontiguousarray(rim_px, dtype=np.float64),
            "rim_py": np.ascontiguousarray(rim_py, dtype=np.float64),
            "rim_dir": np.ascontiguousarray(rim_dir, dtype=np.float64),
            "batch_n": np.ascontiguousarray(batch_n, dtype=np.int64),
            "b_px": np.ascontiguousarray(b_px, dtype=np.float64),
            "b_py": np.ascontiguousarray(b_py, dtype=np.float64),
            "b_hx": np.ascontiguousarray(b_hx, dtype=np.float64),
            "b_hy": np.ascontiguousarray(b_hy, dtype=np.float64),
            "b_dir": np.ascontiguousarray(b_dir, dtype=np.float64),
            "N_pf": len(pf_i),
            "pf_i": np.ascontiguousarray(pf_i, dtype=np.int64) if pf_i else np.empty((0, 5), dtype=np.int64),
            "pf_f": np.ascontiguousarray(pf_f, dtype=np.float64) if pf_f else np.empty((0, 7), dtype=np.float64),
            "N_grp": len(grps_i),
            "grp_i": np.ascontiguousarray(grps_i, dtype=np.int64) if grps_i else np.empty((0, 5), dtype=np.int64),
            "N_mem": len(mems_i),
            "mem_i": np.ascontiguousarray(mems_i, dtype=np.int64) if mems_i else np.empty((0, 3), dtype=np.int64),
            "mem_f": np.ascontiguousarray(mems_f, dtype=np.float64) if mems_f else np.empty(0, dtype=np.float64),
            "N_rows": len(rows_i),
            "N_r": r_count,
            "N_g": len(bounds_i),
            "rows_i": np.ascontiguousarray(rows_i, dtype=np.int64),
            "rows_f": np.ascontiguousarray(rows_f, dtype=np.float64),
            "bounds_i": np.ascontiguousarray(bounds_i, dtype=np.int64) if bounds_i else np.empty((0, 7), dtype=np.int64),
            "bounds_f": np.ascontiguousarray(bounds_f, dtype=np.float64) if bounds_f else np.empty((0, 3), dtype=np.float64),
        }
        capsule = _NATIVE.fast_opt_create(spec)
        return cls(capsule, np.array(scales, dtype=np.float64), labels, r_count, len(bounds_i), len(rows_i), spec)
