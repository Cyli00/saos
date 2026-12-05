"""逐行验证优化器 Jacobian。运行 uv run tests/rtc/optim2_jacobian_check.py --help。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

import omnibus
from saos.backend import rtc_lens
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_merit import Evaluator, Row
from saos.backend.rtc_optim import Problem
from saos.protocol import ErrorCode, SaosError, write_json

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MODES = {
    "finite-real": "direct-sequential-obna-85-angle-real",
    "finite-paraxial": "direct-sequential-epd-85-object_height-paraxial",
}
CASES = ("sequential", "iris", "reflective", "folded", "mixed", "non_sequential", "sequential-solve",
         "opd-solve", "model-glass", "config-pickup", *MODES, "omnibus")
OMNIBUS = tuple(f"omnibus-{k}" for k in omnibus.BY_NAME)
PUPILS = ((1, -.31, .19, 1.), (2, .21, -.32, 1.7), (3, .41, .25, .8),
          (1, .17, -.43, .6), (2, -.38, -.21, 2.), (3, -.29, .35, 1.2))


def read_fixture(path):
    return json.loads(path.read_text(encoding="utf-8"))


def make_problem(case, tmpdir, unavailable=None):
    keys = ["1.curvature", "1.thickness", "2.curvature"]
    path = FIXTURES / "cases" / f"{case}.zmx"
    if case in MODES or case in OMNIBUS or case in ("omnibus", "config-pickup", "opd-solve"):
        path = tmpdir / f"{case}.zmx"
        if case == "omnibus" or case in OMNIBUS:
            mode = case.removeprefix("omnibus-") if case in OMNIBUS else "series_radial"
            source = rtc_lens.dump(omnibus.BY_NAME[mode].build())
        elif case == "opd-solve":
            probes = read_fixture(FIXTURES / "rtc/optim/solves.json")["probes"]
            source = probes["Thickness.OpticalPathDifference"]["zmx"]
        elif case == "config-pickup":
            source = read_fixture(FIXTURES / "rtc/optim/dependencies.json")["config"]["zmx"]
        else:
            source = read_fixture(FIXTURES / f"rtc/modes/{MODES[case]}.json")["zmx"]
        path.write_text(source, encoding="utf-8")
    elif case in ("sequential-solve", "model-glass"):
        path = FIXTURES / "cases/sequential.zmx"

    backend = RtcBackend(path, standalone=True)
    if case == "iris":
        keys.append("6.semi_diameter")
    elif case == "folded":
        keys = ["2.par3", "5.curvature", "5.thickness"]
    elif case in ("sequential", "model-glass"):
        backend.set_solve(3, "thickness", {"type": "fixed"})
        keys.append("1.conic")
        if case == "model-glass":
            backend.set_param("1.material", {"nd": 1.5168, "vd": 64.17, "dpgf": 0.})
            keys = ["1.nd", "1.vd"]
    elif case == "omnibus":
        keys += ["1.par3", "2.par17"]
    elif case == "config-pickup":
        keys = ["config.1.1"]

    def row(kind, surf=0, wave=0, px=0., py=0., weight=1.):
        if case in OMNIBUS:
            wave = min(wave, backend.lens.num_waves)
        return Row(kind, [surf, wave, 0., .37, px, py, 0., 0.], weight=weight)

    image = len(backend.lens.surfaces) - 1
    rows = [row(kind, image, 2, .31, -.27) for kind in ("REAX", "REAY", "REAR")]
    rows += [row(kind, 0, 2, .31, -.27) for kind in ("TRAX", "TRAY", "TRAR", "OPDC")]
    for kind in ("TRCX", "TRCY", "TRAC", "OPDX", "OPDM"):
        samples = sorted(PUPILS) if kind == "OPDM" else PUPILS
        rows.extend(row(kind, 0, wave, px, py, weight) for wave, px, py, weight in samples)
    rows.extend(Row(kind, [0.] * 8, weight=1.) for kind in ("EFFL", "EPDI", "ENPP", "EXPD", "EXPP"))
    rows.extend(Row(kind, [1., 0., 0., 0., 0., 0., 0., 0.], weight=1.)
                for kind in ("CTVA", "CVVA", "ETVA", "CTGT", "CVLT", "ETLT"))
    rows.extend(row(kind, image, 2, .31, -.27) for kind in ("REAA", "REAB", "REAC", "RAGX", "RAGY"))
    rows.extend(row(kind, 0, 1) for kind in ("WFNO", "ISFN", "TOTR", "PIMH", "AMAG"))
    rows.extend(Row(kind, [1., 2.] + [0.] * 6, weight=.75) for kind in ("SUMM", "DIFF", "PROD"))
    if case == "opd-solve":
        rows.extend(Row(kind, [3.] + [0.] * 7, weight=1.) for kind in ("CTVA", "CTGT"))
    if case == "config-pickup":
        rows = []
        for cfg in (1, 2):
            rows.extend([
                Row("CONF", [cfg] + [0.] * 7),
                Row("CTVA", [2.] + [0.] * 7, weight=1.),
                Row("REAY", [image, 1., 0., .3, .1, .3, 0., 0.], weight=1.),
            ])
    if case in OMNIBUS:
        surfaces = backend.lens.surfaces[1:-1]
        native = [f"{s.index}.par{j}" for s in surfaces for j in sorted(s.variable_params)]
        if not native:
            native = [f"{s.index}.curvature" for s in surfaces if s.curvature]
        backend.vary(1, "thickness", True)
        thickness = next((k for k in backend.variables() if k.startswith(f"config.{backend.config}.")
                          and backend.config_cell_target(k) == (1, "thickness")), "1.thickness")
        keys = list(dict.fromkeys([thickness, *native[:1]]))
        operands = {"REAX", "REAY", "TRCX", "TRCY", "OPDX", "EFFL", "ISFN", "CTVA", "CTGT"}
        rows = [r for r in rows if r.type in operands]
        edge_surface = int(native[0].split(".")[0]) if native else 1
        for axis in range(4):
            for mode in (0, 1):
                params = [edge_surface, axis, 0., mode, 0., 0., 0., 0.]
                rows.extend(Row(kind, params, weight=1.) for kind in ("ETVA", "ETLT", "TTVA"))
        operands.update(("ETVA", "ETLT", "TTVA"))
        for operand in sorted(operands):
            group = [r for r in rows if r.type == operand]
            try:
                result = Evaluator(backend, group).evaluate()
                reason = ", ".join(sorted(set(result.failed.values())))
            except SaosError as exc:
                if exc.code != ErrorCode.BACKEND_UNSUPPORTED:
                    raise
                reason = exc.message
            if reason:
                rows = [r for r in rows if r.type != operand]
                if unavailable is not None:
                    unavailable[operand] = reason
    return Problem(backend, rows, keys)


def vectors(point):
    return np.concatenate((point.r, point.g))


def richardson(problem, base, levels=31, fresh_problem=None, branches=None):
    """用 h 与 0.75h 两组对称步长各自外推至四阶和六阶；每个分量独立选步长。

    误差估计来自两组之间和前后两层之间的差异。OPD 求值用相近的大光程相减，
    选步长时另按镜头长度/波长估计消差噪声。只有连续两层都支持另一条局部分支
    才舍弃较宽的稳定区间。待验 Jacobian 不参与这些选择。
    """
    expected = np.full((len(vectors(base)), len(problem.keys)), np.nan)
    uncertainty = np.full_like(expected, np.inf)
    best_score = np.full_like(expected, np.inf)
    length = sum(abs(s.thickness) for s in problem.backend.lens.surfaces if np.isfinite(s.thickness))
    opd_roundoff_scale = np.zeros(len(expected))
    for i, k in enumerate(problem.targets()):
        row = problem.rows[k - 1]
        if row.type in ("OPDC", "OPDX", "OPDM"):
            wave = problem.backend.lens.wavelengths[row.int2 - 1][0]
            opd_roundoff_scale[i] = np.sqrt(row.weight) * length / (wave * .001)
    try:
        for j, key in enumerate(problem.keys):
            span = problem.spans[j]
            if key.endswith(".curvature"):
                span = max(span, .002)
            if key.endswith(".semi_diameter"):
                span = max(span, .1 * abs(base.x[j]))
            if ".par" in key:
                surface = problem.backend.lens.surface(int(key.split(".")[0]))
                span = max(span, .5 if surface.type == "COORDBRK" else .02)
            span *= 16
            sampled = []
            changes = {}
            selected_step = np.full(len(expected), np.nan)
            candidate_step = np.zeros(len(expected))
            candidate_value = np.full(len(expected), np.nan)
            prev = extrapolated = previous_sixth = None
            for level in range(levels):
                h = span * .5 ** level
                samples = []
                for step in (h, h * .75):
                    xp, xm = base.x.copy(), base.x.copy()
                    xp[j] += step
                    xm[j] -= step
                    if xp[j] == xm[j]:
                        break
                    try:
                        first = fresh_problem() if fresh_problem else problem
                        plus = first.measure(xp)
                        second = fresh_problem() if fresh_problem else problem
                        minus = second.measure(xm)
                    except NotImplementedError:
                        break
                    if plus is None or minus is None or plus.labels != base.labels or minus.labels != base.labels:
                        break
                    a, b = vectors(plus), vectors(minus)
                    samples.append((a - b) / (xp[j] - xm[j]))
                if len(samples) != 2:
                    prev = extrapolated = previous_sixth = None
                    continue
                central = np.array(samples)
                sampled.append((h, central))
                if prev is not None:
                    current = (4 * central - prev) / 3
                    if extrapolated is not None:
                        sixth = (16 * current - extrapolated) / 15
                        floor = np.finfo(float).eps * (abs(a) + abs(b)) / step
                        opd_noise = np.finfo(float).eps * opd_roundoff_scale / step
                        candidates = [(current, extrapolated, 15)]
                        if previous_sixth is not None:
                            candidates.append((sixth, previous_sixth, 63))
                        next_value = np.full(len(expected), np.nan)
                        for estimates, coarser, order_factor in candidates:
                            value = estimates.mean(axis=0)
                            scatter = abs(estimates[0] - estimates[1])
                            error = abs(estimates - coarser).max(axis=0) / order_factor + scatter + floor
                            score = (error + opd_noise) / np.maximum(1e-9, 1e-6 * abs(value))
                            tolerance = np.maximum(1e-9, 1e-6 * abs(value))
                            previous_tolerance = np.maximum(1e-9, 1e-6 * abs(expected[:, j]))
                            separated = ((score <= 1.) & (best_score[:, j] <= 1.) &
                                         (abs(value - expected[:, j]) > 4 * np.maximum(tolerance, previous_tolerance)))
                            next_value[separated] = value[separated]
                            repeated = separated & (candidate_step == 2 * h) & (abs(value - candidate_value) <= 2 * tolerance)
                            for i in np.flatnonzero(repeated):
                                changes.setdefault(int(i), []).append({
                                    "broader_h": selected_step[i], "broader_value": expected[i, j],
                                    "nearer_h": h, "nearer_value": value[i],
                                })
                            use = ((score < best_score[:, j]) & ~separated) | repeated
                            selected_step[use] = h
                            best_score[use, j] = score[use]
                            expected[use, j] = value[use]
                            uncertainty[use, j] = error[use]
                        candidate_step = np.where(np.isfinite(next_value), h, 0.)
                        candidate_value = next_value
                        previous_sixth = sixth
                    extrapolated = current
                prev = central
            if branches is not None:
                for i, events in changes.items():
                    branches.append({
                        "component": i, "variable": key, "changes": events,
                        "selected_h": selected_step[i], "selected_value": expected[i, j],
                        "central_differences": [[h, float(data[0, i]), float(data[1, i])] for h, data in sampled],
                    })
    finally:
        problem.apply(base.x)
    return expected, uncertainty


def check(case, tmpdir, method):
    unavailable = {}
    try:
        problem = make_problem(case, tmpdir, unavailable)
    except SaosError as exc:
        if (case in ("mixed", "non_sequential") or case in OMNIBUS) and exc.code == ErrorCode.BACKEND_UNSUPPORTED:
            return {"case": case, "refusal": exc.code, "reason": exc.message}
        raise
    if case in ("mixed", "non_sequential"):
        raise ValueError(f"unexpectedly admitted {case}")
    base = problem.measure(problem.values())
    if base is None:
        raise ValueError(f"{case}: {problem.evaluator.evaluate().failed}")
    measured = np.vstack(problem.jacobian(base, method=method))
    differenced = set(problem.differenced_rows)
    fresh_problem = (lambda: make_problem(case, tmpdir)) if case == "opd-solve" else None
    branches = []
    reference, uncertainty = richardson(problem, base, fresh_problem=fresh_problem, branches=branches)
    ids = problem.targets() + [int(s.split()[1]) if s.startswith("row ") else 0 for s in base.labels]
    for branch in branches:
        row = ids[branch.pop("component")]
        branch.update(row=row, type=problem.rows[row - 1].type if row else "model bound")
    limit = np.maximum(1e-9, abs(reference) * 1e-6)
    failures = []
    counts = {"analytic": 0, "differenced": 0, "uncertain": 0, "outside": 0}
    maxima = {kind: {"relative": 0., "absolute_near_zero": 0.} for kind in ("analytic", "differenced")}
    for i, row in enumerate(ids):
        for j, key in enumerate(problem.keys):
            kind = "differenced" if row in differenced or method == "difference" else "analytic"
            counts[kind] += 1
            ref, actual = reference[i, j], measured[i, j]
            certain = bool(np.isfinite(ref) and uncertainty[i, j] <= limit[i, j])
            if certain and np.isfinite(actual):
                delta = abs(actual - ref)
                if abs(ref) <= .001:
                    maxima[kind]["absolute_near_zero"] = max(maxima[kind]["absolute_near_zero"], delta)
                else:
                    maxima[kind]["relative"] = max(maxima[kind]["relative"], delta / abs(ref))
            if not certain:
                counts["uncertain"] += 1
            if not np.isfinite(actual) or not certain or abs(actual - ref) > limit[i, j]:
                counts["outside"] += int(certain)
                failures.append(dict(row=row, type=problem.rows[row - 1].type if row else "model bound",
                                     variable=key, method=kind, actual=float(actual), reference=float(ref),
                                     uncertainty=float(uncertainty[i, j]), certain=certain))
    return dict(case=case, counts=counts, maxima=maxima, differenced_rows=sorted(differenced), unavailable=unavailable, step_branches=branches, exceptions=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", choices=CASES + OMNIBUS, nargs="*")
    parser.add_argument("--omnibus", action="store_true", help="Check all omnibus prescriptions through the RTC optimizer")
    parser.add_argument("--method", choices=("hybrid", "difference"), default="hybrid")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        reports = []
        for case in args.cases or (OMNIBUS if args.omnibus else CASES):
            report = check(case, Path(tmp), args.method)
            reports.append(report)
            print(case, report.get("counts", report.get("refusal")), flush=True)
    if args.output:
        write_json(args.output, reports)
    return int(any(r.get("exceptions") for r in reports))


if __name__ == "__main__":
    sys.exit(main())
