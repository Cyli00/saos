"""rtc 实例的评价函数：OpticStudio 的操作数行格式、.zmx 读写、批量求值、优化向导。
The rtc instance's merit function: OpticStudio's operand rows, .zmx reading and writing, batched evaluation and the wizard.

行与 OpticStudio 的评价函数编辑器同构：type、params（Int1、Int2、Data1…Data6）、target、weight。.zmx 里每行写成
``OP Int1 Int2 D1 D2 D3 D4 Target Weight D5 D6``（rtc 的 fixtures/lenses 与 fixtures/rounds 里 OpticStudio 24.1 存盘所见），
所以 rtc 存盘的镜头在第 4 阶段原样交给 OpticStudio。
Rows mirror OpticStudio's merit editor; in a .zmx a row is ``OP Int1 Int2 D1 D2 D3 D4 Target Weight D5 D6`` as OpticStudio
24.1 saves it, so a lens saved on rtc goes to OpticStudio unchanged in stage 4.

评价函数值按 OpticStudio 的定义：MF² = Σ W·(V−T)² / Σ W（W > 0 的行）。边界类操作数（*GT、*LT、MN**、MX**）满足时值等于目标、
不计入，越界时取实际值。光线类行按 (结构, 波长, 视场) 合并成一次批量追迹。
The merit value follows OpticStudio: MF² = Σ W·(V−T)² / Σ W over rows with W > 0. Boundary operands take their target
when met and their actual value otherwise.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from rtc import coating_operands, lens_data, registry
from rtc.analysis import ray_operands
from saos.backend import rtc_math
from saos.protocol import ErrorCode, SaosError

# 不参与评价函数值的行
INERT = frozenset({"BLNK", "DMFS", "USYM"})
STATE = frozenset({"IMSF", "FDMO", "FDRE", "PRIM"})
CONTROL = frozenset({"ENDX", "GOTO", "SKIS", "SKIN"})
# 边界类：(实际值的取法, 方向)；方向 ">" 为下限、"<" 为上限
VALUE_BOUNDS = {prefix+"VA" for prefix in (*[f"P{i}" for i in range(1, 9)], *[f"I{i}" for i in range(1, 7)], "TC", "XD")
                if prefix+"VA" in registry.OPERANDS.table()}
BOUNDARY = {
    **{name: (name, direction) for name, direction in ray_operands.BOUNDS.items()},
    **{name[:2]+suffix: (name, direction) for name in VALUE_BOUNDS for suffix, direction in (("GT", ">"), ("LT", "<"))},
    "CTGT": ("CTVA", ">"), "CTLT": ("CTVA", "<"),
    "CVGT": ("CVVA", ">"), "CVLT": ("CVVA", "<"),
    "COGT": ("COVA", ">"), "COLT": ("COVA", "<"),
    "PMGT": ("PMVA", ">"), "PMLT": ("PMVA", "<"),
    "OPGT": ("OPVA", ">"), "OPLT": ("OPVA", "<"),
    "ABGT": ("ABSO", ">"), "ABLT": ("ABSO", "<"),
    "MCOG": ("MCOV", ">"), "MCOL": ("MCOV", "<"),
    **{name: (name, direction) for name, direction in lens_data.BOUNDARIES.items()},
    **{name: (name, direction) for name, direction in coating_operands.BOUNDARIES.items()},
}
LENS_DATA = frozenset({"CTVA", "CVVA", "COVA", "PMVA"})
ARITHMETIC = rtc_math.ARITHMETIC
# 相对主光线（逐条有定义）与相对质心（按同组行求质心）的像差行
CHIEF_ABERRATIONS = frozenset({"TRAR", "TRAX", "TRAY", "ANAR", "ANAX", "ANAY", "OPDC"})
ANGULAR_GROUPS = frozenset({"ANAC", "ANCX", "ANCY"})
GROUP_ABERRATIONS = ANGULAR_GROUPS | frozenset({"TRAC", "TRCX", "TRCY", "OPDX", "OPDM"})
# 质心参考的光斑行：OpticStudio 对同一视场的各波长用同一个复色质心（2026-11-14 真机，sequential 上 Spot Radius/X/Y
# 三种向导：按波长各求质心差到 3.7e-4 mm，改为全部波长的行按行权重求一个质心后差 1e-14 mm）
SPOT_GROUPS = ANGULAR_GROUPS | frozenset({"TRAC", "TRCX", "TRCY"})
ABERRATIONS = CHIEF_ABERRATIONS | GROUP_ABERRATIONS
CONTRAST = frozenset({"MECS", "MECT"})
WAVEFRONT = frozenset({"OPDC", "OPDX", "OPDM"})
# 向导：(数据类型, 参考) → 操作数。波前一行照 OpticStudio 24.1 向导实际写出的操作数（2026-11-10 真机逐项枚举）：
# Chief Ray 写出的是按均值参考的 OPDM，Unreferenced 才是按主光线参考的 OPDC。
WIZARD_OPERANDS = {
    ("wavefront", "centroid"): ("OPDX",), ("wavefront", "chiefray"): ("OPDM",), ("wavefront", "unreferenced"): ("OPDC",),
    ("spotradius", "centroid"): ("TRAC",), ("spotradius", "chiefray"): ("TRAR",),
    ("spotx", "centroid"): ("TRCX",), ("spotx", "chiefray"): ("TRAX",),
    ("spoty", "centroid"): ("TRCY",), ("spoty", "chiefray"): ("TRAY",),
    ("spotx+y", "centroid"): ("TRCX", "TRCY"), ("spotx+y", "chiefray"): ("TRAD", "TRAE"),
    ("angularradius", "centroid"): ("ANAC",), ("angularradius", "chiefray"): ("ANAR",),
    ("angularx", "centroid"): ("ANCX",), ("angularx", "chiefray"): ("ANAX",),
    ("angulary", "centroid"): ("ANCY",), ("angulary", "chiefray"): ("ANAY",),
    ("contrast", "centroid"): ("MECS", "MECT"), ("contrast", "chiefray"): ("MECS", "MECT"),
}


@dataclass
class Row:
    type: str
    # Int1、Int2、Data1…Data6
    params: list[float] = field(default_factory=lambda: [0.0] * 8)
    target: float = 0.0
    weight: float = 0.0
    comment: str = ""

    @property
    def int1(self) -> int:
        return int(self.params[0])

    @property
    def int2(self) -> int:
        return int(self.params[1])

    @property
    def data(self) -> list[float]:
        return list(self.params[2:8])


def _padded(values: list[float]) -> list[float]:
    return [float(v) for v in values] + [0.0] * (8 - len(values))


def from_specs(specs: list[dict[str, Any]]) -> list[Row]:
    """saos.ctx.rows.compile_rows 的结果 → 行。/ compile_rows output → rows."""
    return [Row("BLNK") if s["type"] == "OOFF" else Row(s["type"], _padded(s["params"]), float(s["target"]), float(s["weight"])) for s in specs]


def from_lens(lens) -> list[Row]:
    """rtc.zmx.Lens 的 MFE 行（数值列 Int1 Int2 D1–D4 Target Weight D5 D6）→ 行。"""
    out = []
    for k, raw in enumerate(lens.mfe, 1):
        op = raw.op.upper()
        if op == "OOFF":
            out.append(Row("BLNK"))
            continue
        if op == "BLNK":
            out.append(Row("BLNK", comment=raw.raw[4:].strip()))
            continue
        n = (list(raw.numbers) + [0.0] * 10)[:10]
        for column, value in enumerate(n, 1):
            if not math.isfinite(value):
                raise SaosError(ErrorCode.BAD_ARGS, f"merit row {k} {op}, column {column}: expected a finite number, got {value}")
        out.append(Row(op, [n[0], n[1], n[2], n[3], n[4], n[5], n[8], n[9]], n[6], n[7]))
    return out


def _num(v: float) -> str:
    v = float(v)
    return str(int(v)) if v.is_integer() and abs(v) < 1e15 else repr(v)


def to_lines(rows: list[Row]) -> list[str]:
    """行 → .zmx 的 MFE 行（OpticStudio 24.1 存盘的列序）。"""
    out = []
    for r in rows:
        if r.type == "BLNK":
            out.append(f"BLNK {r.comment}".rstrip() + " ")
            continue
        p = r.params
        values = [p[2], p[3], p[4], p[5], r.target, r.weight, p[6], p[7]]
        out.append(f"{r.type} {int(p[0])} {int(p[1])} " + " ".join(_num(v) for v in values))
    return out


def merit_operands() -> frozenset[str]:
    """rtc 的评价函数能算的全部操作数。/ Every operand rtc's merit function computes."""
    from saos.backend.rtc import RAY_OPERANDS, SYSTEM_OPERANDS

    return INERT | CONTROL | STATE | {"CONF", "MCOV", "OOFF", "ASBL", "SABR"} | set(BOUNDARY) | LENS_DATA | ARITHMETIC | ABERRATIONS | CONTRAST | RAY_OPERANDS | (SYSTEM_OPERANDS - {"CEHX", "CEHY"}) | {"TTHI", "TOTR"}


def unsupported(message: str, rows: list[int] | None = None) -> SaosError:
    return SaosError(ErrorCode.BACKEND_UNSUPPORTED, message, {"rows": rows} if rows else None)


# ---- 求值

@dataclass
class Result:
    """一次求值：每行的值（边界行满足时为目标）、边界行的实际值（范围类按面列出）、算不出的行。
    One evaluation: every row's value (a met boundary row reads its target), boundary rows' actual values (per surface
    for the range kind), and the rows that could not be computed."""
    values: list[float | None]
    actual: dict[int, list[tuple[str, float]]]
    failed: dict[int, str]
    merit: float
    contributions: list[float]
    hidden: set[int]


@dataclass
class Segment:
    lo: int
    hi: int
    groups: dict[int, list[int]]
    pupils: dict[tuple, dict]
    wavefront: set[tuple]
    # 波长 → 这一波长所有视场拼成的一批 (px, py, hx, hy)
    batches: dict[int, tuple[np.ndarray, ...]]


def _execution_rows(backend, rows):
    if not any(r.type in CONTROL for r in rows):
        return rows
    from rtc.sizing import NON_ROTATIONAL_TYPES

    effective = list(rows)
    config = backend.config
    k = 0
    while k < len(rows):
        row = rows[k]
        k += 1
        if row.type == "CONF":
            config = row.int1
        if row.type not in CONTROL:
            continue
        effective[k-1] = Row("BLNK")
        stop = len(rows)
        if row.type in ("SKIS", "SKIN"):
            surfaces = backend.lens.configured(config).surfaces
            asymmetric = any(s.has_pose or s.type in NON_ROTATIONAL_TYPES or s.ap_dx or s.ap_dy for s in surfaces)
            if (row.type == "SKIS") == asymmetric:
                continue
        ended = row.type == "ENDX"
        if not ended:
            if row.int1 <= k:
                raise unsupported(f"row {k} {row.type} requires a forward destination")
            stop = min(row.int1, len(rows))-1
        for j in range(k, stop):
            effective[j] = Row("CONS", target=0. if ended else rows[j].target)
        k = max(k, stop)
    return effective


class Evaluator:
    """在 RtcBackend 上逐行求值；CONF 行切换后面各行的结构，结束时回到原结构。
    Evaluates rows on an RtcBackend; a CONF row switches the configuration of the rows after it."""

    def __init__(self, backend, rows: list[Row]):
        self.backend = self.source = backend
        self.controls = [i for i, row in enumerate(rows) if row.type in CONTROL]
        rows = self.rows = self.execution_rows(backend, rows)
        self.stateful = any(r.type in STATE for r in rows)
        self.virtual_stop = False
        self.hidden = {i for i, r in enumerate(rows) if r.type == "IMSF"} if self.stateful else set()
        # 选择中间面时原生逐行贡献仍读该行的目标和权重，总 merit 只计恢复原像面的行。
        self.image_weights = {i: rows[i] for i in self.hidden if rows[i].int1 and rows[i].target and rows[i].weight}
        if self.stateful:
            rows = self.rows = [replace(r, weight=0.) if r.type in STATE and (r.type != "IMSF" or r.int1)
                                else r for r in rows]
        self.segments = []
        lo = 0
        for k in range(len(rows) + 1):
            if k == len(rows) or rows[k].type == "CONF" or rows[k].type in STATE:
                self.segments.append(self._compile(rows, lo, k))
                lo = k + 1

    def _key(self, row):
        return (row.int2 or self.backend.lens.primary_wave, float(row.params[2]), float(row.params[3]))

    def _compile(self, rows, lo, hi):
        from saos.backend.rtc import RAY_OPERANDS

        wanted, wavefront = {}, set()
        for row in rows[lo:hi]:
            if row.type in ABERRATIONS or row.type in RAY_OPERANDS or row.type == "TRAD":
                key = self._key(row)
                points = wanted.setdefault(key, {(0.0, 0.0): 0})
                point = (float(row.params[4]), float(row.params[5]))
                if point not in points:
                    points[point] = len(points)
                if row.type in WAVEFRONT:
                    wavefront.add(key)
        rays: dict[int, list[tuple[float, float, float, float]]] = {}
        spans = {}
        for key, points in wanted.items():
            batch = rays.setdefault(key[0], [])
            spans[key] = slice(len(batch), len(batch) + len(points))
            batch += [(px, py, key[1], key[2]) for px, py in points]
        batches = {wave: tuple(np.array(batch).T) for wave, batch in rays.items()}
        pupils = {key: {"index": points, "rays": spans[key]} for key, points in wanted.items()}
        return Segment(lo, hi, _groups(rows, lo, hi), pupils, wavefront, batches)

    # 每次求值前检查一遍能不能算，免得优化跑到一半才发现
    @staticmethod
    def execution_rows(backend, rows: list[Row]) -> list[Row]:
        rows = _execution_rows(backend, rows)
        known = merit_operands()
        bad = [k for k, r in enumerate(rows, 1) if r.type not in known]
        if bad:
            names = sorted({rows[k - 1].type for k in bad})
            details = "".join(f" {n}: {reason}." for n in names if (reason := registry.unreconciled_reason(n)))
            raise unsupported(f"rtc does not compute merit operands {names} (rows {bad[:20]}).{details} "
                              "Replace those rows, or run this merit function on an OpticStudio instance", bad)
        for k, r in enumerate(rows, 1):
            if r.type in {"MTHA", "MTHN", "MTHS", "MTHT", "MTHX"}:
                field, freq, pol, all_configs, pitch = r.data[:5]
                if not (r.int1 in (1, 2) and r.int2 > 0 and field in (1, 2)
                        and 0 <= freq <= 25 and pol == all_configs == pitch == 0):
                    raise unsupported(f"row {k} {r.type}: strict merit replay covers monochromatic fields 1–2, "
                                      "32/64 sampling, default image delta and 0–25 cycles/mm", [k])
            if r.type in {"ANAR", "ANAX", "ANAY", "TRAD", "TRAE"}:
                if r.int1 != 0 or r.int2 < 0:
                    raise unsupported(f"row {k} {r.type} requires Int1 = 0 and a nonnegative wavelength number", [k])
            elif r.type in ABERRATIONS and (r.int1 != 0 or r.int2 < 1):
                raise unsupported(f"row {k} {r.type}: rtc computes these rows with Int1 = 0 and one wavelength (Int2 ≥ 1); rebuild the "
                                  "rows with saos opt merit wizard on the rtc instance", [k])
            if r.type in BOUNDARY and BOUNDARY[r.type][0] in ("OPVA", "ABSO"):
                refs = (r.int1,)
            else:
                refs = rtc_math.references(r) if r.type in ARITHMETIC else ()
            if any(not 1 <= ref < k for ref in refs):
                raise SaosError(ErrorCode.BAD_ARGS, f"row {k} {r.type} refers to rows {refs}; it may only refer to rows before it")

        return rows

    def evaluate(self) -> Result:
        rows = self.rows
        backend = self.backend
        start = backend.config
        values: list[float | None] = [None] * len(rows)
        actual: dict[int, list[tuple[str, float]]] = {}
        failed: dict[int, str] = {}
        tolerance = {}
        worker = copy.copy(self) if self.stateful else self
        image, fields, primary = None, {}, False
        # TOLR 的 Data1 = -2 取前面最后一个 CONF 行的结构；前面没有 CONF 时为 1（configurations.json 实测）
        last_conf = 1
        try:
            for segment in self.segments:
                # PRIM 在这些原生 MFE 行中保留处方的主波长；手册所述动态换波长不适用于它们。
                if primary:
                    for r in rows[segment.lo:segment.hi]:
                        if r.type not in ARITHMETIC | INERT | LENS_DATA | {"REAY", "REAX", "EFFL", "WFNO", "WLEN", "MCOV", "TOTR"}:
                            raise unsupported(f"PRIM followed by {r.type}: temporary primary wavelength has not been reconciled")
                if fields and any(r.type in ("CENX", "CENY") for r in rows[segment.lo:segment.hi]):
                    raise unsupported("FDMO with a field-number centroid has an unreconciled native pupil sampling rule")
                worker._segment(rows, segment, values, actual, failed, tolerance, last_conf)
                if segment.hi < len(rows):
                    marker = rows[segment.hi]
                    if marker.type == "CONF":
                        values[segment.hi] = 0.0
                        backend.select_configuration(marker.int1)
                        last_conf = marker.int1
                        image, fields, primary = None, {}, False
                        worker.backend, worker.virtual_stop = backend, False
                    elif marker.type == "PRIM":
                        if not 0 <= marker.int2 <= len(backend.lens.active_wavelengths):
                            raise unsupported(f"PRIM wavelength {marker.int2} is outside the prescription")
                        primary = marker.int2 != backend.lens.primary_wave
                        values[segment.hi] = 0.
                    else:
                        if marker.type == "IMSF":
                            image = marker
                            values[segment.hi] = 0.
                        elif marker.type == "FDRE":
                            if not 1 <= marker.int1 <= len(backend.lens.fields):
                                raise unsupported(f"FDRE field {marker.int1} is outside the prescription")
                            fields.pop(marker.int1, None)
                        else:
                            fields[marker.int1] = marker.data
                        worker.backend, worker.virtual_stop = self._state_backend(image, fields)
        finally:
            backend.select_configuration(start)
        merit, contributions = merit_value(rows, values)
        if self.image_weights:
            contribution_rows = list(rows)
            for i, original in self.image_weights.items():
                contribution_rows[i] = original
            _, contributions = merit_value(contribution_rows, values)
        if any(rows[i].type == "ASIN" and (arg := values[rows[i].int1-1]) is not None and abs(arg) > 1.
               for i in failed):
            merit = 9e9
        for i in self.controls:
            if self.rows[i].type == "BLNK":
                values[i] = None
        return Result(values, actual, failed, merit, contributions, self.hidden)

    def _state_backend(self, marker, fields):
        from rtc.analysis.fans import intermediate_image

        original = self.source
        if fields:
            trial = copy.copy(original)
            trial.lens = copy.deepcopy(original.lens)
            trial._systems, trial._view = {}, None
            sx, sy = original._system(original.lens.primary_wave)._field_scale()
            for number, data in fields.items():
                if not 1 <= number <= len(trial.lens.fields):
                    raise unsupported(f"FDMO field {number} is outside the prescription")
                if trial.lens.vignetting and any(trial.lens.vignetting[number-1]):
                    raise unsupported("FDMO replacing pre-existing field vignetting factors is not reconciled")
                trial.lens.fields[number-1] = data[0]*sx, data[1]*sy, trial.lens.fields[number-1][2]
            if trial._system(trial.lens.primary_wave)._field_scale() != (sx, sy):
                raise unsupported("FDMO that changes the field normalization extent is not reconciled")
            original = trial
        if marker is None:
            return original, False
        if marker.int2 not in (0, 1):
            raise unsupported("IMSF Refocus must be 0 or 1")
        if marker.int1 in (0, original.surface_count()-1):
            return original, False
        system = original._system(original.lens.primary_wave)
        if not 1 <= marker.int1 < original.surface_count():
            raise unsupported(f"IMSF surface {marker.int1} is outside the prescription")
        virtual_stop = system.stop is not None and marker.int1 < system.items[system.stop].index
        if system.lens.field_type in ("OP2", "OP3"):
            raise unsupported("IMSF with image-height fields requires converting the original chief rays to object fields")
        trial = copy.copy(original)
        try:
            trial.lens = intermediate_image(system, marker.int1, refocus=bool(marker.int2))
        except (ValueError, NotImplementedError) as exc:
            raise unsupported(f"IMSF: {exc}") from exc
        trial.config, trial._systems, trial._view = 1, {}, None
        return trial, virtual_stop

    def _segment(self, rows, segment, values, actual, failed, tolerance, last_conf) -> None:
        """一个结构内的一段行：先把光线类行按 (波长, 视场) 合并追迹，再逐行求值。"""
        from saos.backend.rtc import RAY_OPERANDS

        if self.virtual_stop:
            rows = list(rows)
            for k in range(segment.lo, segment.hi):
                r = rows[k]
                if r.type in RAY_OPERANDS and r.int1 >= 1:
                    rows[k] = replace(r, params=[r.int1+1, *r.params[1:]])
                elif r.type not in ARITHMETIC | INERT | {"TOTR", "EFFL", "WFNO", "WLEN", "MCOV"}:
                    raise unsupported(f"IMSF before the stop: surface numbering for {r.type} is not reconciled")
        traces = self._traces(segment)
        zernike_end = segment.lo
        trad_y = 0.0
        try:
            contrast = self._contrast(rows, segment)
        except NotImplementedError as exc:
            raise unsupported(f"rtc: {exc}") from exc
        for k in range(segment.lo, segment.hi):
            r = rows[k]
            try:
                if r.type in INERT:
                    values[k] = 0.0
                elif r.type in ("ASBL", "SABR"):
                    from saos.backend.rtc_desens import as_built

                    try:
                        values[k] = as_built(self.backend, r.int1, r.int2, r.data[0], sab=r.type == "SABR")
                        self.backend._used.add(r.type)
                    except NotImplementedError as exc:
                        raise unsupported(str(exc), [k + 1]) from exc
                elif r.type == "TOLR":
                    from rtc.system import catalog
                    from rtc.tolerance.desens import tolerance_result

                    if r.int1 not in (0, 1, 2):
                        raise ValueError("TOLR Data must be 0, 1 or 2")
                    if self.backend is not self.source:
                        raise unsupported("TOLR after FDMO or IMSF: a tolerance run on the changed fields or image surface "
                                          "has not been reconciled", [k + 1])
                    glasses = self.backend.glasses
                    if glasses is not None and Path(glasses.folder).resolve() != Path(catalog().folder).resolve():
                        raise unsupported("TOLR runs the tolerance engine on rtc's default glass catalog folder; this instance "
                                          "reads another one", [k + 1])
                    key = r.int2, r.data[0], last_conf
                    if key not in tolerance:
                        try:
                            tolerance[key] = tolerance_result(self.backend.lens, r.int2, r.data[0], last_conf)
                        except NotImplementedError as exc:
                            raise unsupported(str(exc), [k + 1]) from exc
                    values[k] = tolerance[key][r.int1]
                    self.backend._used.add("TOLR")
                elif r.type == "TRAD":
                    entry = traces[self._key(r)]
                    i = entry["index"][tuple(r.data[2:4])]
                    if entry["block"].error[i] or not np.isfinite(entry["cy"]):
                        trad_y = math.nan
                        raise ValueError("TRAD ray or reference lost")
                    values[k] = float(entry["x"][i] - entry["cx"])
                    trad_y = float(entry["y"][i] - entry["cy"])
                elif r.type == "TRAE":
                    values[k] = trad_y
                elif r.type in CONTRAST:
                    values[k] = contrast[k]
                elif r.type in ABERRATIONS:
                    values[k] = self._aberration(rows, k, traces, segment.groups)
                elif r.type in RAY_OPERANDS:
                    entry = traces[self._key(r)]
                    ray = entry["index"][(float(r.params[4]), float(r.params[5]))]
                    values[k] = self.backend._ray_value(r.type, self.backend._index(r.int1), entry["system"], entry["block"], ray,
                                                        tuple(r.params[2:6]))
                elif r.type == "ZERN":
                    if k >= zernike_end:
                        from rtc.analysis.zernike import group_values
                        from rtc.registry import Request
                        from saos.backend.rtc import _Source

                        zernike_end = k + 1
                        while zernike_end < segment.hi:
                            other = rows[zernike_end]
                            if other.type != "ZERN" or other.int2 != r.int2 or other.data != r.data:
                                break
                            zernike_end += 1
                        request = Request(_Source(self.backend), r.int1, r.int2, tuple(r.data))
                        try:
                            values[k:zernike_end] = group_values(request, [row.int1 for row in rows[k:zernike_end]])
                        except NotImplementedError as exc:
                            raise unsupported(str(exc)) from exc
                        except ValueError as exc:
                            failed.update({index: str(exc) for index in range(k, zernike_end)})
                        self.backend._used.add("ZERN")
                elif r.type in BOUNDARY:
                    how, direction = BOUNDARY[r.type]
                    found = self._actual(how, r, values)
                    actual[k] = found
                    clip = min if direction == ">" else max
                    values[k] = r.target + sum(clip(0.0, v - r.target) for _, v in found)
                elif r.type == "MCOV":
                    values[k] = self._mce(r)[1]
                elif r.type in LENS_DATA:
                    values[k] = self._lens_data(r.type, r)
                elif r.type in ARITHMETIC:
                    values[k] = float(rtc_math.evaluate(r, values))
                else:
                    values[k] = float(self.backend.operand(r.type, r.int1, r.int2, r.data))
                    if r.type in ("DXDX", "DXDY", "DYDX", "DYDY") and 0 < abs(values[k]) < .01:
                        # 原生 ±0.001 瞳坐标差分与 rtc 最差相差 8.44e-12 镜头单位，接近零时相对精度不足。
                        raise unsupported(f"row {k+1} {r.type}: ray-fan slope falls below the measured "
                                          "0.01 lens-unit range for 1e-9 relative accuracy", [k+1])
            except SaosError as exc:
                if exc.code == ErrorCode.BACKEND_UNSUPPORTED:
                    raise
                failed[k] = exc.message
            except (ValueError, ZeroDivisionError, FloatingPointError) as exc:
                failed[k] = str(exc)
            if values[k] is not None and not math.isfinite(values[k]):
                failed[k] = f"{r.type} is not finite"
                values[k] = None

    # ---- 光线

    def _traces(self, segment) -> dict[tuple, dict[str, Any]]:
        """(波长, Hx, Hy) → 这一视场所需全部光瞳点的追迹结果（像面坐标、OPD）。"""
        from rtc.psf import opd_from_trace, reference_sphere
        from rtc.trace import trace

        out = {}
        backend = self.backend
        waves = len(backend.lens.active_wavelengths)
        primary = backend.lens.primary_wave
        chiefs: dict[tuple, Any] = {}
        spheres: dict[tuple, Any] = {}

        def primary_chief(hx: float, hy: float):
            """主波长主光线在这一视场的 (像面 x, y, l, m, 是否到达像面, 追迹块)。OpticStudio 的 TRAR/TRAX/TRAY 和 OPD 行在
            非主波长上仍以它为参考（2026-11-10 真机；用本波长主光线时 TRAR 差 1.4e-4 mm、OPDC 差 1.2e-2 个波）。"""
            if (hx, hy) not in chiefs:
                system = backend._system(primary)
                rays = segment.pupils.get((primary, hx, hy))
                block = whole[primary].part(rays["rays"]) if rays is not None and primary in whole else trace(system, [0.0], [0.0], hx, hy)
                block = replace(block, vig=np.zeros_like(block.vig))
                image = len(system.items) - 1
                chiefs[hx, hy] = (float(block.x[0, image]), float(block.y[0, image]), float(block.l[0, image]), float(block.m[0, image]),
                                      bool(block.error[0] == 0), block)
            return chiefs[hx, hy]

        def primary_sphere(hx: float, hy: float):
            """只有波前行需要主波长参考球；出瞳探针追不到像面时返回原因，由波前行报失败。"""
            if (hx, hy) not in spheres:
                try:
                    spheres[hx, hy] = reference_sphere(backend._system(primary), primary_chief(hx, hy)[-1], 0)
                except ValueError as exc:
                    spheres[hx, hy] = str(exc)
            return spheres[hx, hy]

        whole = {}
        for wave, batch in segment.batches.items():
            if not 1 <= wave <= waves:
                raise SaosError(ErrorCode.BAD_ARGS, f"merit rows use wavelength {wave}; the lens has 1–{waves}")
            try:
                whole[wave] = trace(backend._system(wave), *batch)
            except NotImplementedError as exc:
                raise unsupported(f"rtc: {exc}") from exc
        for key, pupil in segment.pupils.items():
            points = pupil["index"]
            system = backend._system(key[0])
            block = whole[key[0]].part(pupil["rays"])
            image = len(system.items) - 1
            ok = block.error == 0
            cx, cy, cl, cm, chief_ok, _ = primary_chief(key[1], key[2])
            entry = {"index": points, "block": block, "system": system, "x": block.x[:, image], "y": block.y[:, image], "ok": ok,
                     "chief_ok": bool(ok[0]) and chief_ok, "cx": cx, "cy": cy, "cl": cl, "cm": cm, "l": block.l[:, image], "m": block.m[:, image]}
            if key in segment.wavefront:
                try:
                    sphere = primary_sphere(key[1], key[2])
                    if isinstance(sphere, str):
                        raise ValueError(sphere)
                    if block.vig[0]:
                        block = replace(block, vig=np.zeros_like(block.vig))
                    opd, good = opd_from_trace(system, block, chief_index=0, hx=key[1], hy=key[2], reference=sphere,
                                                experimental=not system.has_pose, include_vignetted=True)
                except NotImplementedError as exc:
                    raise unsupported(f"rtc: {exc}") from exc
                except ValueError as exc:
                    opd, good = np.full(len(points), np.nan), np.zeros(len(points), dtype=bool)
                    entry["opd_error"] = str(exc)
                entry["opd"] = opd / (system.wavelength * 1e-3)
                entry["opd_ok"] = good
            out[key] = entry
        return out

    def _contrast(self, rows, segment):
        """Moore–Elliott 对比度：各波长与视场的四条瞳缘光线决定两方向的剪切量，同组两套光瞳点一起追。"""
        from rtc.psf import opd_from_trace, reference_sphere
        from rtc.trace import trace

        groups = {}
        fields = self.backend.lens.fields
        for k in range(segment.lo, segment.hi):
            r = rows[k]
            if r.type in CONTRAST:
                field, freq = r.data[:2]
                if int(field) != field or not 1 <= field <= len(fields) or freq <= 0 or not 1 <= r.int2 <= len(self.backend.lens.active_wavelengths):
                    raise SaosError(ErrorCode.BAD_ARGS, f"row {k+1} {r.type} requires a field, a wavelength and a positive frequency")
                groups.setdefault((r.int2, int(field), freq), []).append(k)
        out = {}
        for (wave, field, freq), group in groups.items():
            system = self.backend._system(wave)
            x, y, _ = fields[field-1]
            sx, sy = system._field_scale()
            hx, hy = x / sx if sx else 0., y / sy if sy else 0.
            primary = self.backend._system(self.backend.lens.primary_wave)
            chief = trace(primary, [0.], [0.], hx, hy)
            sphere = reference_sphere(primary, replace(chief, vig=np.zeros_like(chief.vig)))
            rim = trace(system, [0., 1., -1., 0., 0.], [0., 0., 0., 1., -1.], hx, hy)
            if rim.error.any():
                raise unsupported("Moore-Elliott pupil shear requires four traceable rim rays")
            d = np.column_stack((rim.l[:, -1], rim.m[:, -1], rim.n[:, -1]))
            numerical_apertures = abs(system.items[-1].n_after) * np.linalg.norm(np.cross(d[0], d[1:]), axis=1)
            na = (numerical_apertures[::2] + numerical_apertures[1::2]) / 2
            if np.any(na == 0):
                raise unsupported("Moore-Elliott pupil shear is undefined for zero image-space NA")
            p = np.array([rows[k].data[2:4] for k in group])
            axis = np.array([0 if rows[k].type == "MECS" else 1 for k in group])
            wavelength = system.wavelength * 1e-3
            q = p.copy()
            at = (np.arange(len(group)), axis)
            q[at] -= np.where(p[at] >= 0, 1., -1.) * wavelength * freq / na[axis]
            block = trace(system, np.r_[0., p[:, 0], q[:, 0]], np.r_[0., p[:, 1], q[:, 1]], hx, hy)
            opd, _ = opd_from_trace(system, replace(block, vig=np.zeros_like(block.vig)), hx=hx, hy=hy, reference=sphere,
                                    experimental=not system.has_pose)
            original, shifted = np.split(opd[1:], 2)
            clear = block.vig[1:1 + len(group)] == 0
            delta = np.where(clear, (shifted - original) / wavelength, 0.)
            out.update(zip(group, delta))
        return out

    def _aberration(self, rows, k, traces, groups) -> float:
        r = rows[k]
        key = self._key(r)
        entry = traces[key]
        i = entry["index"][(float(r.data[2]), float(r.data[3]))]
        if r.type in WAVEFRONT:
            if not entry["opd_ok"][i]:
                raise ValueError(entry.get("opd_error") or f"ray (Hx {key[1]}, Hy {key[2]}, Px {r.data[2]}, Py {r.data[3]}) does not reach the image")
        elif r.type in ANGULAR_GROUPS:
            if entry["block"].error[i]:
                raise ValueError("angular aberration ray lost")
        elif not entry["ok"][i] or not entry["chief_ok"]:
            raise ValueError(f"ray (Hx {key[1]}, Hy {key[2]}, Px {r.data[2]}, Py {r.data[3]}) or its chief ray does not reach the image")
        if r.type == "OPDC":
            return float(entry["opd"][i])
        angular = r.type.startswith("AN")
        x, y = ("l", "m") if angular else ("x", "y")
        if r.type in CHIEF_ABERRATIONS:
            ref = (entry["cl"], entry["cm"]) if angular else (entry["cx"], entry["cy"])
        else:
            ref = _group_reference(rows, groups[k], entry, r.type, lambda m: traces[self._key(rows[m])])
        if r.type not in WAVEFRONT:
            dx, dy = entry[x][i] - ref[0], entry[y][i] - ref[1]
            if r.type in ("TRAR", "TRAC", "ANAC", "ANAR"):
                return math.hypot(dx, dy)
            return float(dx if r.type.endswith(("X", "D")) else dy)
        # OpticStudio 的倾斜在像方方向余弦上拟合，各波长共用，piston 逐波长扣除。
        a, bx, by = ref
        return float(entry["opd"][i] - (a + bx * entry["l"][i] + by * entry["m"][i]))

    # ---- 镜头数据

    def _lens_data(self, kind: str, r: Row) -> float:
        backend = self.backend
        surface = r.int1
        if kind == "CTVA":
            return float(backend.get_param(f"{surface}.thickness"))
        if kind == "CVVA":
            return float(backend.get_param(f"{surface}.curvature"))
        if kind == "COVA":
            return float(backend.get_param(f"{surface}.conic"))
        return float(backend.get_param(f"{surface}.par{r.int2}"))

    def _mce(self, r):
        data = self.source.configurations()
        keys = self.source.lens.row_keys()
        row = min(max(1, r.int1), len(keys))
        config = min(max(1, r.int2), data["count"])
        record = next((op for op in data["operands"] if op["row"] == row), None)
        if record is None or isinstance(record["values"][config-1], str):
            raise unsupported(f"{r.type} requires a numeric multi-configuration operand at row {row}")
        return f"config.{config}.{row}", float(record["values"][config-1])

    def _actual(self, how: str, r: Row, values) -> list[tuple[str, float]]:
        if how == "MCOV":
            return [self._mce(r)]
        if how in ray_operands.BOUNDS:
            wave = r.data[4]
            if not wave.is_integer():
                raise ValueError("wavelength number must be an integer")
            system = self.backend._system(int(wave) or self.backend.lens.primary_wave)
            found = ray_operands.angle_bounds(system, how, r.int1, r.int2, r.data)
            return [(f"surface {index}", value) for index, value in found]
        if how in VALUE_BOUNDS:
            return [(f"surface {r.int1}", self.backend.operand(how, r.int1, r.int2, r.data))]
        if how in LENS_DATA:
            return [(f"surface {r.int1}", self._lens_data(how, r))]
        if how in ("OPVA", "ABSO"):
            v = values[r.int1 - 1]
            if v is None:
                raise ValueError(f"row {r.int1} has no value")
            return [(f"row {r.int1}", abs(v) if how == "ABSO" else float(v))]
        if how == "ZTHI":
            return [("configurations", self.backend.operand("ZTHI", r.int1, r.int2, r.data))]
        try:
            if how in coating_operands.BOUNDARIES:
                return coating_operands.components(self.backend.lens, how, r.int1, r.int2)
            actual = lens_data.components(self.backend._system(self.backend.lens.primary_wave), how, r.int1, r.int2, r.data)
        except NotImplementedError as exc:
            raise unsupported(f"{how}: {exc}") from exc
        return [(f"surface {i}", value) for i, value in actual]


def _groups(rows, lo, hi) -> dict[int, list[int]]:
    """同视场的连续参考行分组；OPDM 独立使用各波长的均值，其他参考跨波长。"""
    out: dict[int, list[int]] = {}
    current: list[int] = []
    for k in range(lo, hi):
        r = rows[k]
        if r.type not in GROUP_ABERRATIONS:
            current = []
            continue
        if current:
            p = rows[current[0]]
            if (p.type != r.type and {p.type, r.type} != {"TRCX", "TRCY"}) or (p.int2 != r.int2 and r.type == "OPDM") or (p.data[0], p.data[1]) != (r.data[0], r.data[1]):
                current = []
        current.append(k)
        out[k] = current
    return out


def _group_reference(rows, group: list[int], entry, kind: str, entry_of=None):
    """同视场的加权质心或波前参考。不同波长各去均值，倾斜共用方向余弦的加权中心。"""
    spans = kind != "OPDM" and entry_of is not None
    cache = (entry_of(group[0]) if spans else entry).setdefault("refs", {})
    key = (kind, group[0])
    if key in cache:
        return cache[key][entry["system"].wavelength] if kind == "OPDX" else cache[key]
    w = np.array([max(rows[k].weight, 0.0) for k in group], dtype=float)
    if not w.any():
        w = np.ones(len(group))
    px = np.array([rows[k].data[2] for k in group])
    mirrored = bool(px.any()) and bool((px >= 0).all() or (px <= 0).all())
    entries = [entry_of(k) if entry_of is not None else entry for k in group]
    pick = [(e, e["index"][(float(rows[k].data[2]), float(rows[k].data[3]))]) for e, k in zip(entries, group)]
    valid_key = "ok" if kind in SPOT_GROUPS else "opd_ok"
    keep = np.array([e[valid_key][i] for e, i in pick], dtype=bool)
    if not keep.any():
        raise ValueError(entry.get("opd_error") or "no ray of this group reaches the image")
    w = w[keep]
    if not w.any():
        w = np.ones_like(w)

    def column(name):
        return np.array([e[name][i] for e, i in pick])[keep]

    axial = rows[group[0]].data[:2] == [0., 0.]
    if kind in SPOT_GROUPS:
        x, y = ("l", "m") if kind.startswith("AN") else ("x", "y")
        mirror_x = rows[group[0]].data[0] == 0. if kind in ANGULAR_GROUPS else mirrored
        ref = (0.0 if mirror_x else float(np.average(column(x), weights=w)),
               0.0 if mirrored and axial else float(np.average(column(y), weights=w)))
    elif kind == "OPDM":
        ref = (float(np.average(column("opd"), weights=w)), 0., 0.)
    else:
        opd = column("opd")
        wavelength = np.array([e["system"].wavelength for e in entries])[keep]
        piston = {}
        for wave in np.unique(wavelength):
            mask = wavelength == wave
            piston[wave] = np.average(opd[mask], weights=w[mask]) if w[mask].any() else opd[mask].mean()
            opd[mask] -= piston[wave]
        directions = np.column_stack((column("l"), column("m")))
        center = np.average(directions, axis=0, weights=w)
        directions -= center
        if mirrored:
            directions[:, 0] = 0.
            if axial:
                directions[:, 1] = 0.
        root_w = np.sqrt(w)
        tilt = np.linalg.lstsq(directions * root_w[:, None], opd * root_w, rcond=None)[0]
        cache[key] = {wave: (p - center @ tilt, *tilt) for wave, p in piston.items()}
        return cache[key][entry["system"].wavelength]
    cache[key] = ref
    return ref


def merit_value(rows: list[Row], values: list[float | None]) -> tuple[float, list[float]]:
    """OpticStudio 的评价函数值与各行贡献（%）；有正权重的行算不出时为 inf。
    OpticStudio's merit value and each row's contribution (%); inf when a row with positive weight has no value."""
    total_w, total = 0.0, 0.0
    parts = [0.0] * len(rows)
    for k, r in enumerate(rows):
        if r.type in INERT or r.type == "CONF" or r.weight <= 0:
            continue
        v = values[k]
        if v is None:
            return math.inf, [0.0] * len(rows)
        parts[k] = r.weight * (v - r.target) ** 2
        total += parts[k]
        total_w += r.weight
    if total_w <= 0:
        return 0.0, parts
    contributions = [100.0 * p / total if total > 0 else 0.0 for p in parts]
    return math.sqrt(total / total_w), contributions


# ---- 优化向导

def _pupil_grid(rings, arms, grid, obscuration, ptv, axial, symmetric):
    if grid:
        coords = [(2 * k + 1 - grid) / grid for k in range(grid)]
        return [(x, y, (4 if axial else 2) if symmetric else 1)
                for x in coords for y in coords if x*x + y*y < 1 and (not symmetric or (x > 0 and (not axial or y > 0)))]
    if ptv:
        radii = np.sin(np.arange(1, rings + 1) * math.pi / (2 * rings + 1))
        masses = np.full(rings, arms, dtype=float)
    else:
        nodes, weights = np.polynomial.legendre.leggauss(rings)
        radii = np.sqrt(obscuration**2 + (1 - obscuration**2) * (nodes + 1) / 2)
        masses = weights * (math.pi / 2)
    count = 1 if symmetric and axial else arms // 2 if symmetric else arms
    samples = []
    for j in range(count):
        angle = 0 if count == 1 else math.radians(90 - (j + .5) * 360 / arms)
        samples.extend((r * math.cos(angle), r * math.sin(angle), w / count) for r, w in zip(radii, masses))
    return samples


def _wizard_bounds(lens, bounds):
    used = [key for key in ("air", "glass") if bounds[key] is not None]
    if not used:
        return [Row("BLNK", comment="No air or glass constraints.")]
    label = "Default individual " + " and ".join(used) + " thickness boundary constraints."
    for key in bounds:
        if key not in used:
            label += f" No {key} constraints."
    rows = [Row("BLNK", comment=label)]
    sign = 1
    for surface in lens.surfaces[1:-1]:
        if surface.mirror:
            sign *= -1
        for key in used:
            medium = "A" if key == "air" else "G"
            operators = ("MNC", "MXC", "MNE") if sign > 0 else ("MXC", "MNC", "MXE")
            rows.extend(Row(op + medium, _padded([surface.index, surface.index]), sign * target, 1.0)
                        for op, target in zip(operators, bounds[key]))
    return rows


def wizard_rows(lens, settings: dict[str, Any], *, glasses=None) -> list[Row]:
    """按 OpticStudio 序列向导生成各结构的边界与光瞳采样行。GQ 使用环臂积分，RA 使用单元格中心并可删去渐晕光线。"""
    if settings.get("criterion") == "as_built":
        from .rtc_desens import wizard

        return wizard(lens, settings, glasses)
    if settings.get("criterion") == "center_weighted_spot":
        if extra := sorted(set(settings) - {"criterion", "start_at"}):
            raise SaosError(ErrorCode.BAD_ARGS, f"center_weighted_spot only takes start_at, got {extra}")
        from saos.backend.rtc_aut import center_weighted_spot_rows

        return center_weighted_spot_rows(lens, settings.get("start_at", 1))
    known = {"type", "data", "reference", "rings", "arms", "glass", "air", "start_at", "assume_axial_symmetry",
             "integration", "grid", "delete_vignetted", "overall_weight", "configuration", "obscuration",
             "manufacturing_yield_weight"}
    extra = sorted(set(settings) - known)
    if extra:
        raise SaosError(ErrorCode.BAD_ARGS, f"optimization wizard settings {extra} unknown; allowed {sorted(known)}")

    def integer(name, default, low, high):
        v = settings.get(name, default)
        if isinstance(v, bool) or not isinstance(v, int) or not low <= v <= high:
            raise SaosError(ErrorCode.BAD_ARGS, f"wizard {name} must be an integer from {low} to {high}")
        return v

    def number(name, default):
        v = settings.get(name, default)
        if isinstance(v, bool) or not isinstance(v, (float, int)) or not math.isfinite(v):
            raise SaosError(ErrorCode.BAD_ARGS, f"wizard {name} must be a finite number")
        return v

    kind = str(settings.get("type", "RMS")).upper()
    if kind not in ("RMS", "PTV"):
        raise SaosError(ErrorCode.BAD_ARGS, f"wizard type must be RMS or PTV, got {kind!r}")
    data = str(settings.get("data", "Wavefront")).lower().replace(" ", "")
    reference = str(settings.get("reference", "Centroid")).lower().replace(" ", "")
    operands = WIZARD_OPERANDS.get((data, reference))
    if operands is None:
        raise SaosError(ErrorCode.BAD_ARGS, f"wizard data/reference {data!r}/{reference!r} is unknown")
    integration = str(settings.get("integration", "GQ")).upper()
    rings, arms = integer("rings", 3, 1, 20), integer("arms", 6, 6, 10)
    grid = integer("grid", 4, 4, 204) if integration == "RA" else 0
    if integration not in ("RA", "GQ") or grid % 2 or arms % 2:
        raise SaosError(ErrorCode.BAD_ARGS, "choose integration GQ or RA, arms 6, 8 or 10, and an even grid size")
    symmetric = settings.get("assume_axial_symmetry", True)
    delete = settings.get("delete_vignetted", False)
    if not isinstance(symmetric, bool) or not isinstance(delete, bool):
        raise SaosError(ErrorCode.BAD_ARGS, "assume_axial_symmetry and delete_vignetted must be booleans")
    weight = number("overall_weight", 1)
    yield_weight = number("manufacturing_yield_weight", 0)
    if yield_weight < 0:
        raise SaosError(ErrorCode.BAD_ARGS, "manufacturing_yield_weight must be nonnegative")
    obscuration = abs(number("obscuration", 0))
    if obscuration >= 1:
        obscuration = 0
    bounds = {key: settings.get(key) for key in ("glass", "air")}
    for name, bound in bounds.items():
        if bound is not None and not (isinstance(bound, list) and len(bound) == 3 and
                                      all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in bound)):
            raise SaosError(ErrorCode.BAD_ARGS, f"wizard {name} requires three finite numbers")
    cfg = integer("configuration", 0, 0, max(1, lens.num_configs))
    configs = [cfg] if cfg else range(1, max(1, lens.num_configs) + 1)
    single_component = data.endswith(("x", "y")) and data != "spotx+y"
    use_symmetry = symmetric and not single_component
    label = data.replace("spot", "spot ").replace("angular", "angular ")
    ref_label = "chief" if reference == "chiefray" else reference
    name = f"Sequential merit function: {kind} {label} {ref_label}"
    if data == "contrast":
        name = "contrast s+t S Wgt = 1.0000 T Wgt = 1.0000 Contrast at 30 lp/MM"
    elif single_component or data == "spotx+y":
        components = "xy" if data == "spotx+y" else data[-1]
        name += "".join(f" {component.upper()} Wgt = 1.0000" for component in components)
    name += (f" RA {grid} x {grid} rays" + (" delete vignetted" if delete else "")) if grid else f" GQ {rings} rings {arms} arms"
    if weight != 1:
        name += f" Overall Wgt = {weight:.4f}"
    rows = [Row("DMFS"), Row("BLNK", comment=name)]
    if yield_weight:
        rows.append(Row("BLNK", comment=f"High Manufacturing Yield mode is on, weight = {yield_weight:.4f}"))
    if obscuration and not grid:
        rows.append(Row("BLNK", comment=f"Pupil obscuration = {obscuration:.4f}"))
    natural_symmetry = (all(x == 0 for x, _, _ in lens.fields) and
                        all(s.type in ("STANDARD", "EVENASPH", "PARAXIAL") and not s.has_pose and not s.ap_dx and not s.ap_dy for s in lens.surfaces))
    if symmetric and not natural_symmetry:
        rows.append(Row("USYM"))
    sx = max((abs(x) for x, _, _ in lens.fields), default=0.0)
    sy = max((abs(y) for _, y, _ in lens.fields), default=0.0)
    if lens.field_normalization != "rectangular":
        sx = sy = max((math.hypot(x, y) for x, y, _ in lens.fields), default=0.0)
    waves = lens.active_wavelengths
    scale = weight / (len(waves) * len(lens.fields))
    for config in configs:
        if lens.num_configs > 1:
            rows.append(Row("CONF", _padded([config])))
        rows.extend(_wizard_bounds(lens, bounds))
        systems = {}
        for f, (x, y, fw) in enumerate(lens.fields, 1):
            hx, hy = (x / sx if sx else 0.0), (y / sy if sy else 0.0)
            rows.append(Row("BLNK", comment=f"Operands for field {f}."))
            points = _pupil_grid(rings, arms, grid, obscuration, kind == "PTV" and data != "contrast",
                                 not (hx or hy), use_symmetry)
            yield_rows = []
            for w, (um, ww) in enumerate(waves, 1):
                sample = points
                if grid and delete:
                    from rtc.system import OpticalSystem
                    from rtc.trace import trace

                    if w not in systems:
                        systems[w] = OpticalSystem(lens, um, config=config, glasses=glasses, allow_unverified=True)
                    px, py, _ = np.asarray(points).T
                    rays = trace(systems[w], px, py, hx, hy)
                    sample = [p for p, keep in zip(points, (rays.error == 0) & (rays.vig == 0)) if keep]
                coords = [float(f), 30.] if data == "contrast" else [hx, hy]
                if yield_weight and w == lens.primary_wave:
                    from rtc.system import OpticalSystem
                    from rtc.tolerance.desens import hyld_supported

                    if w not in systems:
                        systems[w] = OpticalSystem(lens, um, config=config, glasses=glasses, allow_unverified=True)
                    system = systems[w]
                    changes = [it for k, it in enumerate(system.items) if it.n_after != system.n_before(k)]
                    if refused := [it.index for it in changes if not hyld_supported(it)]:
                        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED,
                                        f"rtc: manufacturing_yield_weight would put HYLD rows on surfaces {refused}; "
                                        "rtc evaluates HYLD only at refracting Standard and Even Asphere surfaces")
                    surfaces = [it.index for it in changes]
                    for px, py, area in sample:
                        yield_rows.extend(Row("HYLD", _padded([i, w, hx, hy, px, py]), 0.,
                                              yield_weight * scale * fw * ww * area) for i in surfaces)
                for px, py, area in sample:
                    for op in operands:
                        rows.append(Row(op, _padded([0, w, *coords, px, py]), 0., scale * fw * ww * area))
            rows.extend(yield_rows)
    return rows
