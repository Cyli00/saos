from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import numpy as np
from scipy.linalg import cho_solve

from saos.backend import rtc_merit
from saos.backend.rtc_fast_opt import FastOpt
from saos.budget import Budget, Stop, checkpoint_interval, stalled
from saos.protocol import ErrorCode, SaosError

FEASIBLE_TOL = 1e-9
MODEL_BOUNDS = {"nd": (1.35, 2.2), "vd": (15.0, 100.0)}
DAMPING_TRIES = 12
SEARCH_KEEP = 10


@dataclass
class Point:
    x: np.ndarray
    r: np.ndarray
    g: np.ndarray
    scale: np.ndarray
    merit: float
    labels: list[str] = field(default_factory=list)
    row_values: list[float | None] = field(default_factory=list)

    actual: dict = field(default_factory=dict)

    @property
    def phi(self) -> float:
        return float(self.r @ self.r)

    @property
    def violation(self) -> float:
        if not self.g.size:
            return 0.0
        return float(np.max(np.maximum(0.0, -self.g) / self.scale))

    @property
    def violation_norm(self) -> float:
        if not self.g.size:
            return 0.0
        return float(np.linalg.norm(np.maximum(0.0, -self.g) / self.scale))

    @property
    def feasible(self) -> bool:
        return self.violation <= FEASIBLE_TOL


class Problem:

    jacobian_method = "hybrid"

    def __init__(self, backend, rows: list[rtc_merit.Row], keys: list[str]):
        self.backend = backend
        self.keys = list(keys)
        self.evaluator = rtc_merit.Evaluator(backend, rows)
        self.rows = self.evaluator.rows
        self.budget: Budget | None = None
        self.differenced_rows: list[int] = []
        self.evaluations = 0
        self.steps = np.array([variable_step(backend, k) for k in self.keys])
        self.spans = np.array([variable_span(backend, k) for k in self.keys])
        self.bounds = [MODEL_BOUNDS.get(k.split(".", 1)[1]) for k in self.keys]
        self._fast = FastOpt.try_compile(self)

    def __getstate__(self):
        state = self.__dict__.copy()
        state["_fast"] = None
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)
        self._fast = FastOpt.try_compile(self)

    def values(self) -> np.ndarray:
        return np.array([float(self.backend.get_param(k)) for k in self.keys])

    def apply(self, x: np.ndarray, glasses: dict[int, str] | None = None) -> None:
        values: dict[str, Any] = {f"{s}.material": name for s, name in (glasses or {}).items()}
        values.update(zip(self.keys, (float(v) for v in x)))
        self.backend.apply_values(values)
        if glasses:
            self._fast = FastOpt.try_compile(self)

    def targets(self) -> list[int]:
        return [k + 1 for k, row in enumerate(self.rows)
                if row.type not in rtc_merit.INERT and row.type != "CONF" and row.weight > 0 and row.type not in rtc_merit.BOUNDARY]

    def measure(self, x: np.ndarray) -> Point | None:
        if self.budget is not None:
            self.budget.check()
        if self._fast is not None:
            x_arr = np.asarray(x, dtype=float)
            self.evaluations += 1
            res = self._fast.measure(x_arr)
            if self.budget is not None:
                self.budget.check()
            if res is None:
                return None
            r, g, merit = res
            if not math.isfinite(merit):
                return None
            return Point(x_arr.copy(), r, g, self._fast.scale, merit, self._fast.labels)
        return self._evaluate(x)

    def _evaluate(self, x: np.ndarray) -> Point | None:
        try:
            self.apply(x)
        except SaosError as exc:
            if exc.code in (ErrorCode.BAD_ARGS, ErrorCode.VALUE_NOT_APPLIED):
                return None
            raise
        self.evaluations += 1
        result = self.evaluator.evaluate()
        if self.budget is not None:
            self.budget.check()
        if not math.isfinite(result.merit) or any(self.rows[i].type == "ASIN" for i in result.failed):
            return None
        r, g, scale, labels = [], [], [], []
        for k, row in enumerate(self.rows):
            if row.type in rtc_merit.INERT or row.type == "CONF" or row.weight <= 0:
                continue
            if row.type in rtc_merit.BOUNDARY:
                direction = rtc_merit.BOUNDARY[row.type][1]
                for label, actual in result.actual.get(k, []):
                    g.append(actual - row.target if direction == ">" else row.target - actual)
                    scale.append(max(abs(row.target), 1e-3))
                    labels.append(f"row {k + 1} {row.type} {label}")
                continue
            r.append(math.sqrt(row.weight) * (result.values[k] - row.target))
        for (lo_hi, value) in zip(self.bounds, x):
            if lo_hi is not None:
                lo, hi = lo_hi
                g += [value - lo, hi - value]
                scale += [max(abs(lo), 1e-3), max(abs(hi), 1e-3)]
                labels += ["model glass lower bound", "model glass upper bound"]
        return Point(np.array(x, dtype=float), np.array(r, dtype=float), np.array(g, dtype=float), np.array(scale, dtype=float),
                     result.merit, labels, result.values, result.actual)

    def jacobian(self, base: Point, *, effects: dict | None = None, method=None) -> tuple[np.ndarray, np.ndarray]:
        from saos.backend.rtc_derivatives import gradients

        method = self.jacobian_method if method is None else method
        if method not in ("hybrid", "difference"):
            raise ValueError("Jacobian method must be hybrid or difference")
        if self._fast is not None and method == "hybrid" and effects is None:
            if self.budget is not None:
                self.budget.check()
            res = self._fast.jacobian(base.x)
            if res is not None:
                J, G = res
                if np.isfinite(J).all() and np.isfinite(G).all():
                    self.differenced_rows = []
                    return J, G
        if not base.row_values:
            base = self._evaluate(base.x) or base
        if not np.array_equal(self.values(), base.x):
            self.apply(base.x)
        if not base.row_values:
            ev = self.evaluator.evaluate()
            base = replace(base, row_values=ev.values, actual=ev.actual)
        n = len(self.keys)
        targets = self.targets()
        weights = np.array([math.sqrt(self.rows[i - 1].weight) for i in targets])
        raw = np.full((len(self.rows), n), np.nan)
        G = np.full((len(base.g), n), np.nan)
        if method == "hybrid":
            gradients(self, base, raw, G)
        J = raw[np.array(targets, dtype=int) - 1] * weights[:, None]
        need_j, need_g = ~np.isfinite(J), ~np.isfinite(G)
        need_raw = ~np.isfinite(raw)
        fallback = {i for i, needed in zip(targets, need_j) if needed.any()}
        fallback.update(int(label.split()[1]) for label, needed in zip(base.labels, need_g)
                        if needed.any() and label.startswith("row "))
        columns = need_j.any(axis=0) | need_g.any(axis=0)
        if effects is not None:
            for i, value in enumerate(base.row_values):
                if value is not None and need_raw[i].any():
                    columns |= need_raw[i]
                    fallback.add(i + 1)
        self.differenced_rows = sorted(fallback)
        span_fraction = .001 if any(self.rows[i - 1].type in ("ASBL", "SABR") for i in fallback) else .01
        try:
            for j in np.flatnonzero(columns):
                if self.budget:
                    self.budget.check()
                def sample(delta, column=j):
                    x = base.x.copy()
                    x[column] += delta
                    trial = self._evaluate(x)
                    if trial is not None and trial.labels == base.labels:
                        values = np.asarray(trial.row_values,dtype=float) if effects is not None else np.empty(0)
                        return np.r_[trial.r,trial.g,values]
                    return None

                diff = None
                if method == "hybrid":
                    h = max(self.spans[j]*span_fraction, self.steps[j]*100)
                    stencil = [sample(offset*h) for offset in (-1.,-.5,.5,1.)]
                    if all(v is not None for v in stencil):
                        lo,midlo,midhi,hi = stencil
                        diff = (8*(midhi-midlo)-(hi-lo))/(6*h)
                if diff is None:
                    values = np.asarray(base.row_values,dtype=float) if effects is not None else np.empty(0)
                    for h in (self.steps[j],-self.steps[j]):
                        trial = sample(h)
                        if trial is not None:
                            diff = (trial-np.r_[base.r,base.g,values])/h
                            break
                if diff is None:
                    continue
                residual, bounds, rows = np.split(diff, [len(J),len(J)+len(G)])
                J[need_j[:,j],j] = residual[need_j[:,j]]
                G[need_g[:,j],j] = bounds[need_g[:,j]]
                if effects is not None:
                    raw[need_raw[:,j],j] = rows[need_raw[:,j]]
        finally:
            if columns.any():
                self.apply(base.x)
        undefined = ~np.isfinite(J).all(axis=0) | ~np.isfinite(G).all(axis=0)
        if undefined.any():
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "no valid derivative samples for the merit or constraint rows",
                            {"variables": [self.keys[j] for j in np.flatnonzero(undefined)], "differenced_rows": self.differenced_rows})
        if effects is not None:
            effects["rows"] = [[float(v) if np.isfinite(v) else None for v in row] for row in raw]
            active = [i for i,r in enumerate(self.rows) if r.weight > 0 and r.type not in rtc_merit.INERT | {"CONF"}]
            total = sum(self.rows[i].weight for i in active)
            merit = sum(self.rows[i].weight * (base.row_values[i] - self.rows[i].target) * raw[i] for i in active)
            effects["merit"] = (merit / (total * base.merit)).tolist() if total and base.merit else [0.] * n
        return J, G


def spectrum(jacobian: np.ndarray) -> dict:
    singular = np.linalg.svd(jacobian, compute_uv=False)
    threshold = singular[0] * max(jacobian.shape) * np.finfo(float).eps if singular.size else 0.0
    rank = int(np.sum(singular > threshold))
    condition = float(singular[0] / singular[-1]) if rank and rank == jacobian.shape[1] else None
    return {"singular_values": singular.tolist(), "rank": rank, "condition_number": condition}


def active_constraints(point: Point, J: np.ndarray, G: np.ndarray) -> dict:
    from scipy.optimize import nnls

    indices = np.flatnonzero(np.abs(point.g) <= FEASIBLE_TOL * point.scale)
    grad = J.T @ point.r
    if indices.size:
        lam, norm = nnls(G[indices].T, grad, maxiter=max(30, 5 * len(indices)))
    else:
        lam, norm = [], np.linalg.norm(grad)
    return {"active": [{"index": int(i) + 1, "label": point.labels[i], "slack": float(point.g[i]), "multiplier": float(value)}
                       for i, value in zip(indices, lam)], "stationarity_norm": float(norm)}


def variable_target(backend, key: str) -> tuple[int, str]:
    if key.startswith("config."):
        return backend.config_cell_target(key)
    surface, param = key.split(".", 1)
    return int(surface), param


def variable_step(backend, key: str) -> float:
    surface, param = variable_target(backend, key)
    value = float(backend.get_param(key))
    h = semi(backend, surface)
    if param == "curvature":
        return max(1e-7 * abs(value), 2e-7 / (h * h))
    if param in ("thickness", "semi_diameter"):
        return max(1e-7 * abs(value), 1e-7)
    if param == "conic":
        return max(1e-7 * abs(value), 1e-7)
    if param.startswith("par"):
        n = int(param[3:])
        if backend.lens.surface(surface).type.upper() == "EVENASPH":
            return 1e-7 / h ** (2 * n)
        return max(1e-7 * abs(value), 1e-9)
    if param.startswith("grid"):
        return max(1e-7 * abs(value), 1e-7)
    if param == "nd":
        return 1e-7
    if param == "vd":
        return 1e-5
    raise SaosError(ErrorCode.BAD_ARGS, f"no difference step for variable {key}")


def variable_span(backend, key: str) -> float:
    surface, param = variable_target(backend, key)
    value = float(backend.get_param(key))
    h = semi(backend, surface)
    if param == "curvature":
        return 0.04 / (h * h)
    if param == "thickness":
        return 0.1 * max(abs(value), 0.5)
    if param == "conic":
        return 0.2 * (abs(value) + 0.5)
    if param.startswith("par"):
        n = int(param[3:])
        if backend.lens.surface(surface).type.upper() == "EVENASPH":
            return 1e-3 * h / h ** (2 * n)
        return 0.1 * max(abs(value), 1e-6)
    return {"nd": 0.03, "vd": 4.0}.get(param, 0.1 * max(abs(value), 1e-3))


def semi(backend, surface: int) -> float:
    lens = backend.lens
    h = lens.surface(surface).semi_diameter
    if h <= 0:
        h = max((s.semi_diameter for s in lens.surfaces[1:]), default=0.0)
    return h if h > 0 else 1.0


def _kkt_step(H: np.ndarray, grad: np.ndarray, G: np.ndarray, g: np.ndarray, scale: np.ndarray,
              active: set[int], restore: float = 1.0) -> tuple[np.ndarray, set[int], np.ndarray, np.ndarray | None]:
    p, n = G.shape
    active = set(active)
    tol = FEASIBLE_TOL
    lam = np.zeros(0)
    d = np.zeros(n)
    L = None
    d0 = None
    if n > 0:
        try:
            L = np.linalg.cholesky(H)
            d0 = cho_solve((L, True), -grad, check_finite=False)
        except np.linalg.LinAlgError:
            L = None
    for _ in range(3 * p + 5):
        idx = sorted(active)
        if not idx:
            if L is not None:
                d = d0
            else:
                d, *_ = np.linalg.lstsq(H, -grad, rcond=None)
            lam = np.zeros(0)
        else:
            A = G[idx]
            target = -g[idx] * np.where(g[idx] < -tol * scale[idx], restore, 1.0)
            solved = False
            if L is not None:
                Y = cho_solve((L, True), A.T, check_finite=False)
                S = A @ Y
                rhs_s = target - A @ d0
                try:
                    lam = np.linalg.solve(S, rhs_s)
                    if np.isfinite(lam).all():
                        d = d0 + Y @ lam
                        solved = True
                except np.linalg.LinAlgError:
                    solved = False
            if not solved:
                K = np.block([[H, -A.T], [A, np.zeros((len(idx), len(idx)))]])
                rhs = np.concatenate([-grad, target])
                sol, *_ = np.linalg.lstsq(K, rhs, rcond=None)
                d, lam = sol[:n], sol[n:]
        release = [(lam[i], c) for i, c in enumerate(idx) if lam[i] < -1e-12 and g[c] > -tol * scale[c]]
        if release:
            active.discard(min(release)[1])
            continue
        if p > 0:
            lin = (g + G @ d) / scale
            candidates = [(lin[c], c) for c in range(p) if c not in active and lin[c] < -tol]
            if candidates:
                active.add(min(candidates)[1])
                continue
        break
    return d, active, lam, L


def local(problem: Problem, *, iterations: int | None = None, deadline: float | None = None,
          should_cancel: Callable[[], bool] | None = None, on_progress: Callable[[dict[str, Any]], None] | None = None,
          start: np.ndarray | None = None, diagnostics: bool = False, escape=None) -> dict[str, Any]:
    started = time.monotonic()
    x0 = problem.values() if start is None else np.asarray(start, dtype=float)
    point = problem.measure(x0)
    if point is None:
        try:
            problem.apply(x0)
        except SaosError as exc:
            if exc.code != ErrorCode.VALUE_NOT_APPLIED:
                raise
            raise SaosError(ErrorCode.BAD_ARGS, f"the starting point cannot be applied: {exc.message}", exc.details) from exc
        raise SaosError(ErrorCode.BAD_ARGS, "the merit function cannot be computed at the starting point (a row has no value, e.g. a ray "
                        "misses or is totally internally reflected); diagnose the start before optimising",
                        {"rows_failed": _failed_rows(problem)})
    initial = point
    mu = 1e-3
    stopped_by = None
    converged = False
    calm = 0
    it = 0
    active: set[int] = set(np.flatnonzero(point.g <= FEASIBLE_TOL * point.scale)) if point.g.size else set()
    budget = Budget(None, should_cancel)
    budget.seconds = None if deadline is None else deadline - budget.started
    problem.budget = budget
    final_diagnostics = None
    differentiated = None
    escape_height = None
    try:
        while iterations is None or it < iterations:
            budget.check()
            it += 1
            J, G = problem.jacobian(point)
            differentiated = point
            residual = point.r
            if escape is not None:
                centers, minimum_height = escape
                if escape_height is None:
                    escape_height = max(minimum_height, np.linalg.norm(J * problem.spans))
                extra, deriv = escape_residual(point.x, centers, problem.spans, escape_height)
                residual = np.r_[residual, extra]
                J = np.vstack((J, deriv))
            objective = point if escape is None else replace(point, r=residual)
            raw_spans = getattr(problem, "spans", None)
            s = np.where(raw_spans > 0.0, raw_spans, 1.0) if raw_spans is not None else np.ones(J.shape[1])
            Js = J * s
            Gs = G * s if G.size else G
            Hs = Js.T @ Js
            grads = Js.T @ residual
            diag = np.diag(Hs).copy()
            mean_d = float(np.mean(diag)) if diag.size else 1.0
            D_diag = diag + 1e-6 * max(mean_d, 1e-12)
            accepted = None
            for _ in range(DAMPING_TRIES):
                restore = 1.0 if point.feasible else 1.0 / (1.0 + mu)
                H_reg = Hs.copy()
                H_reg.flat[::len(D_diag) + 1] += mu * D_diag
                ds, active_try, _, _ = _kkt_step(H_reg, grads, Gs, point.g, point.scale, active, restore)
                d = ds * s
                trial = problem.measure(point.x + d)
                if (escape is None and trial is not None and point.feasible and not trial.feasible
                        and trial.phi < objective.phi and active_try):
                    g_eff = point.g.copy()
                    cur_ds, cur_tr, cur_act = ds, trial, active_try
                    for _ in range(3):
                        g_eff = g_eff + (cur_tr.g - (g_eff + Gs @ cur_ds))
                        ds_soc, act_soc, _, _ = _kkt_step(H_reg, grads, Gs, g_eff, point.scale, cur_act, 1.0)
                        tr_soc = problem.measure(point.x + ds_soc * s)
                        if tr_soc is None:
                            break
                        cur_ds, cur_tr, cur_act = ds_soc, tr_soc, act_soc
                        if cur_tr.feasible:
                            break
                    if cur_tr is not None and _better(cur_tr, objective):
                        trial, ds, d, active_try = cur_tr, cur_ds, cur_ds * s, cur_act
                candidate = trial
                if trial is not None and escape is not None:
                    penalty, _ = escape_residual(trial.x, centers, problem.spans, escape_height)
                    candidate = replace(trial, r=np.r_[trial.r, penalty])
                if candidate is not None and _better(candidate, objective):
                    accepted, active = trial, active_try
                    mu = max(mu / 3.0, 1e-12)
                    break
                mu *= 10.0
            if accepted is None:
                converged = point.feasible
                break
            gain = (objective.phi - candidate.phi) / max(objective.phi, 1e-300)
            point = accepted
            calm = calm + 1 if gain < 1e-10 and point.feasible else 0
            if on_progress is not None:
                if problem._fast is not None:
                    problem.apply(point.x)
                on_progress({"merit": point.merit, "iteration": it, "violation": point.violation,
                             "elapsed_s": round(time.monotonic() - started, 1)})
            if calm >= 2:
                converged = True
                break
        if diagnostics:
            try:
                if differentiated is not point:
                    J, G = problem.jacobian(point)
                final_diagnostics = active_constraints(point, J, G)
            except Stop:
                final_diagnostics = {"unavailable": budget.stopped_by}
            except RuntimeError as exc:
                final_diagnostics = {"unavailable": str(exc)}
    except Stop:
        stopped_by = budget.stopped_by
    finally:
        problem.budget = None
        problem.apply(point.x)
    return {"initial": initial, "final": point, "constraint_diagnostics": final_diagnostics, "iterations": it, "converged": converged, "stopped_by": stopped_by,
            "elapsed_s": round(time.monotonic() - started, 3)}


def orthogonal_sampling(problem, *, iterations=None, deadline=None, should_cancel=None, on_progress=None, diagnostics=False):
    started = time.monotonic()
    budget = Budget(None, should_cancel)
    budget.seconds = None if deadline is None else deadline - budget.started
    x = problem.values()
    initial = point = problem.measure(x)
    if point is None:
        problem.apply(x)
        raise SaosError(ErrorCode.BAD_ARGS, "cannot evaluate the starting merit function")
    n = len(x)
    directions = np.eye(n)
    step = 1.
    cycles = 0
    converged = False
    problem.budget = budget
    try:
        while iterations is None or cycles < iterations:
            budget.check()
            cycles += 1
            start = point
            for direction in directions.T:
                origin = point
                dx = direction * problem.spans * step
                samples = [problem.measure(origin.x + sign*dx) for sign in (-1., 1.)]
                candidates = [p for p in samples if p is not None]
                if all(p is not None and p.feasible for p in samples) and origin.feasible:
                    left, right = samples
                    curve = left.phi + right.phi - 2*origin.phi
                    if curve > 0:
                        t = np.clip((left.phi-right.phi)/(2*curve), -4., 4.)
                        if abs(t) > 1e-12 and abs(abs(t)-1) > 1e-12:
                            trial = problem.measure(origin.x + t*dx)
                            if trial is not None:
                                candidates.append(trial)
                for trial in candidates:
                    if _better(trial, point):
                        point = trial
            displacement = (point.x-start.x)/problem.spans
            length = np.linalg.norm(displacement)
            if length:
                pivot = np.argmax(np.abs(directions.T @ displacement))
                directions, _ = np.linalg.qr(np.column_stack((displacement/length,np.delete(directions,pivot,axis=1))))
            step = min(16., max(.25*step, 1.5*length)) if length else step*.25
            problem.apply(point.x)
            if on_progress:
                on_progress({"merit":point.merit, "iteration":cycles, "violation":point.violation,
                             "elapsed_s":round(time.monotonic()-started,1)})
            if step <= 1e-7:
                converged = point.feasible
                break
    except Stop:
        pass
    finally:
        problem.budget = None
        problem.apply(point.x)
    return {"initial":initial, "final":point, "iterations":cycles, "converged":converged,
            "constraint_diagnostics":{"unavailable":"derivative-free method"}, "algorithm":"od", "stopped_by":budget.stopped_by, "elapsed_s":round(time.monotonic()-started,3)}


def _better(trial: Point, point: Point) -> bool:
    tol = FEASIBLE_TOL
    if trial.violation <= max(point.violation, tol) * (1 + 1e-12) and trial.phi < point.phi * (1 - 1e-15):
        return True
    if point.violation <= tol:
        return False
    return trial.violation < point.violation * (1 - 1e-7) or (
        trial.violation <= point.violation * (1 + 1e-12) and trial.violation_norm < point.violation_norm * (1 - 1e-7))


def _failed_rows(problem: Problem) -> dict[str, str]:
    if not hasattr(problem, "evaluator"):
        return {}
    result = problem.evaluator.evaluate()
    return {str(k + 1): v for k, v in list(result.failed.items())[:20]}


def summary(run: dict[str, Any], problem: Problem) -> dict[str, Any]:
    from saos.budget import outcome

    initial, final = run["initial"], run["final"]
    improved = outcome(initial.merit, final.merit, converged=run["converged"], stopped_by=run["stopped_by"])["improved"]
    violated = [problem_label for problem_label, v in zip(final.labels, (np.maximum(0.0, -final.g) / final.scale) if final.g.size else [])
                if v > FEASIBLE_TOL]
    return {
        "initial_merit": initial.merit, "final_merit": final.merit, "variables": len(problem.keys),
        "targets": int(initial.r.size), "constraints": int(initial.g.size),
        "succeeded": bool(improved and run["stopped_by"] is None and final.feasible),
        "solver_succeeded": final.feasible, "improved": improved, "converged": run["converged"],
        "stopped_by": run["stopped_by"], "elapsed_s": run["elapsed_s"], "iterations": run["iterations"],
        "evaluations": problem.evaluations, "algorithm": run.get("algorithm", "dls"), "differenced_rows": problem.differenced_rows,
        "constraint_handling": "feasibility-first sampling" if run.get("algorithm") == "od" else "exact (active set, Lagrange multipliers)",
        "constraint_diagnostics": run.get("constraint_diagnostics") or {"unavailable": run.get("stopped_by")},
        "violation": {"before": initial.violation, "after": final.violation, "violated_after": violated[:20]},
    }


@dataclass
class Candidate:
    merit: float
    x: np.ndarray
    glasses: dict[int, str]


def escape_residual(x, centers, spans, height):
    displacement = (x-centers)/spans
    residual = height*np.exp(-.5*np.sum(displacement**2,axis=1))
    return residual,-residual[:,None]*displacement/spans


def _local_task(problem: Problem, x0: np.ndarray, glasses: dict[int, str], iterations: int, seconds: float,
                should_cancel: Callable[[], bool] | None = None, centers=(), height=1.) -> dict[str, Any] | None:
    try:
        problem.apply(x0, glasses)
        deadline = time.monotonic() + seconds
        if len(centers):
            excursion = local(problem, iterations=max(1, iterations//2), deadline=deadline, should_cancel=should_cancel,
                              start=x0, escape=(centers,height))
            if excursion["stopped_by"]:
                return {"x": x0, "merit": math.inf, "feasible": False, "stopped_by": excursion["stopped_by"]}
            x0 = excursion["final"].x
        run = local(problem, iterations=iterations, deadline=deadline, should_cancel=should_cancel, start=x0)
    except SaosError as exc:
        if exc.code not in (ErrorCode.BAD_ARGS, ErrorCode.BACKEND_UNSUPPORTED, ErrorCode.VALUE_NOT_APPLIED):
            raise
        return None
    final = run["final"]
    return {"x": final.x, "merit": final.merit, "feasible": final.feasible, "stopped_by": run["stopped_by"]}


_WORKER: Problem | None = None


def _worker_init(blob: bytes) -> None:
    import pickle

    from numba import set_num_threads

    global _WORKER
    set_num_threads(1)
    _WORKER = pickle.loads(blob)


def _worker_task(x0: np.ndarray, glasses: dict[int, str], iterations: int, seconds: float, centers=(), height=1.) -> dict[str, Any] | None:
    try:
        return _local_task(_WORKER, x0, glasses, iterations, seconds, centers=centers, height=height)
    except SaosError as exc:
        return {"error": f"{exc.code}: {exc}"}


class _FastThreadProblem:
    jacobian_method = "hybrid"

    def __init__(self, template: Problem):
        self.keys = template.keys
        self.rows = template.rows
        self.steps = template.steps
        self.spans = template.spans
        self.bounds = template.bounds
        self.budget: Budget | None = None
        self.differenced_rows: list[int] = []
        self.evaluations = 0
        self._fast = template._fast.clone()
        self._x = template.values()

    def values(self) -> np.ndarray:
        return self._x.copy()

    def apply(self, x: np.ndarray, glasses: dict[int, str] | None = None) -> None:
        self._x = np.asarray(x, dtype=float).copy()

    def measure(self, x: np.ndarray) -> Point | None:
        if self.budget is not None:
            self.budget.check()
        x_arr = np.asarray(x, dtype=float)
        self.evaluations += 1
        res = self._fast.measure(x_arr)
        if self.budget is not None:
            self.budget.check()
        if res is None:
            return None
        r, g, merit = res
        if not math.isfinite(merit):
            return None
        return Point(x_arr.copy(), r, g, self._fast.scale, merit, self._fast.labels)

    def jacobian(self, base: Point, *, effects: dict | None = None, method=None) -> tuple[np.ndarray, np.ndarray]:
        if self.budget is not None:
            self.budget.check()
        res = self._fast.jacobian(base.x)
        if res is None:
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "no valid derivative samples for the merit or constraint rows")
        J, G = res
        if not (np.isfinite(J).all() and np.isfinite(G).all()):
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "no valid derivative samples for the merit or constraint rows")
        return J, G


def search(problem: Problem, kind: str, *, max_seconds: float, substitutes: dict[int, list[str]],
           should_cancel: Callable[[], bool] | None = None, on_progress: Callable[[dict[str, Any]], None] | None = None,
           seed: int | None = None, local_iterations: int = 40, rel: float | None = None,
           checkpoint_s: float | None = None, workers: int = 1) -> dict[str, Any]:
    if kind not in ("hammer", "global", "escape"):
        raise SaosError(ErrorCode.BAD_ARGS, "kind must be hammer, global or escape")
    seed = int(time.time_ns() % (2**32)) if seed is None else int(seed)
    rng = np.random.default_rng(seed)
    started = time.monotonic()
    deadline = started + float(max_seconds)
    interval = checkpoint_interval(max_seconds) if checkpoint_s is None else float(checkpoint_s)
    backend = problem.backend
    start_x = problem.values()
    start_glass = {s: str(backend.get_param(f"{s}.material")) for s in substitutes}
    first = local(problem, iterations=local_iterations, deadline=deadline, should_cancel=should_cancel, on_progress=on_progress)
    initial_merit = first["initial"].merit
    best = Candidate(first["final"].merit if first["final"].feasible else math.inf, first["final"].x.copy(), dict(start_glass))
    kept: list[Candidate] = [best] if math.isfinite(best.merit) else []
    systems = 1
    best_at_s = round(time.monotonic() - started, 3) if math.isfinite(best.merit) else None
    checkpoints = [{"elapsed_s": best_at_s or 0.0, "systems": 1, "merit": best.merit if math.isfinite(best.merit) else None,
                    "best_at_s": best_at_s}]
    stopped_by = first["stopped_by"]

    visited = kept.copy() if kind == "escape" else []

    def hills(glasses):
        return np.asarray([c.x for c in visited if c.glasses == glasses]) if kind == "escape" else ()

    height = max(np.linalg.norm(first["initial"].r), 1e-8)

    def propose() -> tuple[np.ndarray, dict[int, str]]:
        base = best if kind != "global" or not kept else Candidate(math.inf, start_x, dict(start_glass))
        sigma = {"hammer": .5, "escape": .35, "global": 2.}[kind]
        x0 = _keep_signs(problem, base.x, base.x + sigma * problem.spans * rng.standard_normal(len(problem.keys)))
        glasses = dict(base.glasses)
        if substitutes and (kind == "global" or rng.random() < 0.5):
            for s in (list(substitutes) if kind == "global" else [int(rng.choice(list(substitutes)))]):
                if substitutes[s]:
                    glasses[s] = str(substitutes[s][int(rng.integers(len(substitutes[s])))])
        return x0, glasses

    def take(run: dict[str, Any] | None, glasses: dict[int, str]) -> str | None:
        nonlocal best, best_at_s, kept, systems
        if run is not None and "error" in run:
            raise SaosError(ErrorCode.INTERNAL_ERROR, f"a search worker failed: {run['error']}")
        systems += 1
        elapsed = round(time.monotonic() - started, 3)
        if run is not None and run["feasible"]:
            found = Candidate(run["merit"], np.asarray(run["x"]).copy(), dict(glasses))
            if found.merit < best.merit * (1 - 1e-12):
                best, best_at_s = found, elapsed
            if kind == "escape":
                same = [c for c in visited if c.glasses == glasses and np.max(np.abs((c.x-found.x)/problem.spans)) <= .01]
                if not same or found.merit < min(c.merit for c in same):
                    visited[:] = [c for c in visited if all(c is not old for old in same)] + [found]
                    kept = sorted(visited, key=lambda c:c.merit)[:SEARCH_KEEP]
            if kind == "global":
                kept = sorted(kept + [found], key=lambda c: c.merit)[:SEARCH_KEEP]
        reason = run["stopped_by"] if run is not None else None
        merit = best.merit if math.isfinite(best.merit) else None
        last = checkpoints[-1]
        if elapsed - last["elapsed_s"] >= interval:
            checkpoints.append({"elapsed_s": elapsed, "systems": systems, "merit": merit, "best_at_s": best_at_s})
            if reason is None and stalled(last["merit"], merit, rel):
                reason = "stalled"
        if on_progress is not None:
            if math.isfinite(best.merit):
                problem.apply(best.x, best.glasses)
            on_progress({"merit": merit, "systems": systems, "elapsed_s": round(elapsed, 1), "best_at_s": best_at_s})
        return reason

    def halted() -> str | None:
        if should_cancel is not None and should_cancel():
            return "cancel"
        return "timeout" if time.monotonic() > deadline else None

    pool = None
    tpool = None
    used_workers = 1
    try:
        if workers > 1 and stopped_by is None and problem._fast is not None and not substitutes:
            from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
            import queue

            used_workers = workers
            q: queue.Queue[_FastThreadProblem] = queue.Queue()
            for _ in range(workers):
                q.put(_FastThreadProblem(problem))

            def _run_threaded(x0, glasses, iters, secs, hills_arr, hval):
                tp = q.get()
                try:
                    return _local_task(tp, x0, glasses, iters, secs, should_cancel, hills_arr, hval)
                finally:
                    q.put(tp)

            tpool = ThreadPoolExecutor(max_workers=workers)
            futures: dict[Any, dict[int, str]] = {}
            while stopped_by is None:
                stopped_by = halted()
                while stopped_by is None and len(futures) < workers:
                    x0, glasses = propose()
                    fut = tpool.submit(_run_threaded, x0, glasses, local_iterations, deadline - time.monotonic(), hills(glasses), height)
                    futures[fut] = glasses
                if not futures:
                    break
                done, _ = wait(futures, timeout=0.05, return_when=FIRST_COMPLETED)
                for fut in done:
                    g_used = futures.pop(fut)
                    stopped_by = take(fut.result(), g_used) or stopped_by
        elif workers > 1 and stopped_by is None:
            import multiprocessing
            import pickle

            used_workers = workers
            pool = multiprocessing.get_context("spawn").Pool(workers, _worker_init, (pickle.dumps(problem),))
            pending: list[tuple[Any, dict[int, str]]] = []
            while stopped_by is None:
                stopped_by = halted()
                while stopped_by is None and len(pending) < workers:
                    x0, glasses = propose()
                    job = pool.apply_async(_worker_task, (x0, glasses, local_iterations, deadline - time.monotonic(), hills(glasses), height))
                    pending.append((job, glasses))
                done = [item for item in pending if item[0].ready()]
                if not done:
                    time.sleep(0.02)
                for item in done:
                    pending.remove(item)
                    stopped_by = take(item[0].get(), item[1]) or stopped_by
        while stopped_by is None:
            stopped_by = halted()
            if stopped_by is None:
                x0, glasses = propose()
                run = _local_task(problem, x0, glasses, local_iterations, deadline - time.monotonic(), should_cancel, hills(glasses), height)
                stopped_by = take(run, glasses)
    finally:
        if tpool is not None:
            tpool.shutdown(wait=False, cancel_futures=True)
        if pool is not None:
            pool.terminate()
            pool.join()
        final = best if math.isfinite(best.merit) else Candidate(math.inf, start_x, dict(start_glass))
        problem.apply(final.x, final.glasses)
    return {"best": final, "kept": kept, "systems": systems, "initial_merit": initial_merit, "stopped_by": stopped_by,
            "elapsed_s": round(time.monotonic() - started, 3), "seed": seed, "start_glass": start_glass,
            "best_at_s": best_at_s, "checkpoints": checkpoints, "workers": used_workers}


def _keep_signs(problem: Problem, base: np.ndarray, x: np.ndarray) -> np.ndarray:
    out = x.copy()
    for j, key in enumerate(problem.keys):
        if key.endswith((".thickness", ".semi_diameter")) and base[j] > 0:
            out[j] = max(out[j], 0.2 * base[j])
        lo_hi = problem.bounds[j]
        if lo_hi is not None:
            out[j] = min(max(out[j], lo_hi[0]), lo_hi[1])
    return out
