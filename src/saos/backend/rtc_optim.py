"""rtc 的局部和全局优化器，提供带精确约束的阻尼最小二乘、正交采样、Hammer、多启动和逃逸搜索。
Local and global rtc optimisers include constrained damped least squares, orthogonal sampling, Hammer, multi-start and escape search.

局部优化（学 CODE V AUT 的做法）：评价函数里的目标行（非边界类、权重 > 0）组成残差 r = √W·(V − T)；边界类行
（CTGT、MNCG、OPGT…，权重 > 0）不进残差，而是不等式约束 g ≥ 0，每步在线性化的约束下用有效集与拉格朗日乘子求解
    min ½‖J·d + r‖² + ½μ·dᵀD·d   s.t.  g_A + G_A·d = 0（A 为有效约束）,
D 为 JᵀJ 的对角（Marquardt 缩放），μ 为阻尼。约束因此被精确满足，而不是像罚项那样以一点违背换残差下降。范围类边界行
（MNCT 等）按面拆成各自的约束。雅可比优先用切向，缺少解析路径的分量用差分。接受准则：约束违背不增加时残差平方和下降，或约束违背明显减小。
Local optimisation (after CODE V's AUT): target rows form the residual; boundary rows become inequality constraints
held exactly through an active set with Lagrange multipliers in the linearised step. Hybrid tangent Jacobian with a per-row difference fallback.

Hammer：反复扰动当前最好解（有换料变量时同时随机换一面玻璃为目录里 n、V 最近的几种之一），再局部优化，更好就留下。
全局搜索：从大幅扰动的多个起点各自局部优化，保留评价函数最小的 10 个。逃逸搜索在已访问解上加排斥残差，再用原评价函数精修和排名。全局方法比较满足约束的解，直到预算用完、进展停滞或取消。
Hammer perturbs the best solution (swapping one glass to a near neighbour when material substitution is on) and
re-optimises; global search optimises from many strongly perturbed starts and keeps the 10 best. Escape search adds a repulsive residual at each known basin, then polishes and ranks candidates on the original merit.
All three methods rank feasible solutions and support a time limit, cancellation and checkpoint-based stopping.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable

import numpy as np

from saos.backend import rtc_merit
from saos.budget import Budget, Stop, checkpoint_interval, stalled
from saos.protocol import ErrorCode, SaosError

# 约束违背在这个相对量以内算满足
FEASIBLE_TOL = 1e-9
# 模型玻璃变量的取值范围（玻璃图的宽边界，不是某家目录的边界）
MODEL_BOUNDS = {"nd": (1.35, 2.2), "vd": (15.0, 100.0)}
# 每次迭代里阻尼最多加大的次数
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
        """约束的最大相对违背；无约束时为 0。/ The largest relative constraint violation; 0 without constraints."""
        if not self.g.size:
            return 0.0
        return float(np.max(np.maximum(0.0, -self.g) / self.scale))

    @property
    def violation_norm(self) -> float:
        """所有违反约束的相对违背二范数；无约束时为 0。"""
        if not self.g.size:
            return 0.0
        return float(np.linalg.norm(np.maximum(0.0, -self.g) / self.scale))

    @property
    def feasible(self) -> bool:
        return self.violation <= FEASIBLE_TOL


class Problem:
    """变量 + 评价函数行 + 后端：给出某组变量值下的残差、约束与评价函数值。
    Variables, merit rows and the backend: residuals, constraints and the merit value at given variable values."""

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

    def values(self) -> np.ndarray:
        return np.array([float(self.backend.get_param(k)) for k in self.keys])

    def apply(self, x: np.ndarray, glasses: dict[int, str] | None = None) -> None:
        """写入 x 和换料，一次重算；任何一项失败时全部恢复。/ Write x and glass substitutions with one recomputation."""
        values: dict[str, Any] = {f"{s}.material": name for s, name in (glasses or {}).items()}
        values.update(zip(self.keys, (float(v) for v in x)))
        self.backend.apply_values(values)

    def targets(self) -> list[int]:
        """残差各分量对应的评价函数行号（从 1 起），顺序同 Point.r：有正权重、不是边界类的行。
        The merit row (1-based) behind each residual component, in Point.r's order."""
        return [k + 1 for k, row in enumerate(self.rows)
                if row.type not in rtc_merit.INERT and row.type != "CONF" and row.weight > 0 and row.type not in rtc_merit.BOUNDARY]

    def measure(self, x: np.ndarray) -> Point | None:
        """在 x 处求值；有正权重的行算不出（光线追不过等）时返回 None。/ Evaluate at x; None when a weighted row fails."""
        if self.budget is not None:
            self.budget.check()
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
        """按行合并解析切向与差分；difference 强制对所有变量作单边差分。"""
        from saos.backend.rtc_derivatives import gradients

        method = self.jacobian_method if method is None else method
        if method not in ("hybrid", "difference"):
            raise ValueError("Jacobian method must be hybrid or difference")
        if not np.array_equal(self.values(), base.x):
            self.apply(base.x)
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
                    trial = self.measure(x)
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
    """残差对未缩放变量的奇异值；不能辨别全部变量时条件数返回 None。"""
    singular = np.linalg.svd(jacobian, compute_uv=False)
    threshold = singular[0] * max(jacobian.shape) * np.finfo(float).eps if singular.size else 0.0
    rank = int(np.sum(singular > threshold))
    condition = float(singular[0] / singular[-1]) if rank and rank == jacobian.shape[1] else None
    return {"singular_values": singular.tolist(), "rank": rank, "condition_number": condition}


def active_constraints(point: Point, J: np.ndarray, G: np.ndarray) -> dict:
    """按终点约束余量选紧约束，对半残差平方和的梯度作非负最小二乘，给出乘子与驻点残差。"""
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
    """变量键对应的 (面号, 面参数)；多重结构的格（config.<c>.<r>）按它那一行的操作数。"""
    if key.startswith("config."):
        return backend.config_cell_target(key)
    surface, param = key.split(".", 1)
    return int(surface), param


def variable_step(backend, key: str) -> float:
    """差分步长：让矢高或折射率的变化在 1e-7 量级。/ A difference step that moves sag or index by about 1e-7."""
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
    """Hammer 扰动的典型幅度：矢高变化约 2% 口径、厚度约 10%。/ The typical Hammer perturbation of a variable."""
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
    """面的半口径；没有口径时取系统里最大的那个，再没有取 1 mm。/ A surface's semi-diameter, with fallbacks."""
    lens = backend.lens
    h = lens.surface(surface).semi_diameter
    if h <= 0:
        h = max((s.semi_diameter for s in lens.surfaces[1:]), default=0.0)
    return h if h > 0 else 1.0


def _kkt_step(H: np.ndarray, grad: np.ndarray, G: np.ndarray, g: np.ndarray, scale: np.ndarray,
              active: set[int], restore: float = 1.0) -> tuple[np.ndarray, set[int], np.ndarray]:
    """有效集法求一步：返回 (d, 最终有效集, 乘子)。最多 3p+5 次增删。已违反的有效约束只要求线性化后恢复 restore 这一比例
    （g + G·d = (1 − restore)·g），其余有效约束要求 g + G·d = 0。
    The active-set step: (d, active set, multipliers). A violated active constraint is asked to recover the fraction
    restore of its violation; the other active constraints are met to first order."""
    p, n = G.shape
    active = set(active)
    tol = FEASIBLE_TOL
    lam = np.zeros(0)
    d = np.zeros(n)
    for _ in range(3 * p + 5):
        idx = sorted(active)
        A = G[idx] if idx else np.zeros((0, n))
        K = np.block([[H, -A.T], [A, np.zeros((len(idx), len(idx)))]])
        target = -g[idx] * np.where(g[idx] < -tol * scale[idx], restore, 1.0)
        rhs = np.concatenate([-grad, target])
        sol, *_ = np.linalg.lstsq(K, rhs, rcond=None)
        d, lam = sol[:n], sol[n:]
        # 满足且乘子为负的约束不该再顶着：去掉最负的一个
        release = [(lam[i], c) for i, c in enumerate(idx) if lam[i] < -1e-12 and g[c] > -tol * scale[c]]
        if release:
            active.discard(min(release)[1])
            continue
        # 线性化后会被违背的约束加进来：加违背最多的一个
        lin = (g + G @ d) / scale
        candidates = [(lin[c], c) for c in range(p) if c not in active and lin[c] < -tol]
        if candidates:
            active.add(min(candidates)[1])
            continue
        break
    return d, active, lam


def local(problem: Problem, *, iterations: int | None = None, deadline: float | None = None,
          should_cancel: Callable[[], bool] | None = None, on_progress: Callable[[dict[str, Any]], None] | None = None,
          start: np.ndarray | None = None, diagnostics: bool = False, escape=None) -> dict[str, Any]:
    """带精确约束的阻尼最小二乘。iterations 为 None 时跑到收敛；deadline 为 time.monotonic() 的截止时刻。
    结束时后端里是找到的最好解。Damped least squares with exact constraints; the backend holds the best point at the end."""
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
            H = J.T @ J
            grad = J.T @ residual
            diag = np.diag(H).copy()
            floor = 1e-12 * (float(diag.max()) if diag.size and diag.max() > 0 else 1.0)
            D = np.diag(np.maximum(diag, floor))
            accepted = None
            for _ in range(DAMPING_TRIES):
                # 违反约束的起点：恢复量随阻尼收缩，否则恢复部分不受阻尼影响、整步越过非线性区后被拒（ar-glasses 复盘）
                restore = 1.0 if point.feasible else 1.0 / (1.0 + mu)
                d, active_try, _ = _kkt_step(H + mu * D, grad, G, point.g, point.scale, active, restore)
                trial = problem.measure(point.x + d)
                candidate = trial
                if trial is not None and escape is not None:
                    penalty, _ = escape_residual(trial.x, centers, problem.spans, escape_height)
                    candidate = replace(trial, r=np.r_[trial.r,penalty])
                if candidate is not None and _better(candidate, objective):
                    accepted, active = trial, active_try
                    mu = max(mu / 3.0, 1e-12)
                    break
                mu *= 10.0
            if accepted is None:
                # 加大阻尼也找不到更好的点：在当前点收敛
                converged = point.feasible
                break
            gain = (objective.phi - candidate.phi) / max(objective.phi, 1e-300)
            point = accepted
            calm = calm + 1 if gain < 1e-10 and point.feasible else 0
            if on_progress is not None:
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
    """在按变量尺度归一的正交方向上离散采样；每轮以接受的合位移更新正交基。"""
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
    """接受准则：违背不增加且残差下降；或者当前违背时，最大违背或违背的二范数减小。
    Acceptance: less residual without more violation, or, while violated, a smaller worst or total violation."""
    tol = FEASIBLE_TOL
    if trial.violation <= max(point.violation, tol) * (1 + 1e-12) and trial.phi < point.phi * (1 - 1e-15):
        return True
    if point.violation <= tol:
        return False
    return trial.violation < point.violation * (1 - 1e-7) or (
        trial.violation <= point.violation * (1 + 1e-12) and trial.violation_norm < point.violation_norm * (1 - 1e-7))


def _failed_rows(problem: Problem) -> dict[str, str]:
    result = problem.evaluator.evaluate()
    return {str(k + 1): v for k, v in list(result.failed.items())[:20]}


def summary(run: dict[str, Any], problem: Problem) -> dict[str, Any]:
    """ZOS 后端 optimize 的结果字段，另加约束与收敛信息。/ The ZOS optimize result fields, plus constraints and convergence."""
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


# ---- Hammer 与全局搜索

@dataclass
class Candidate:
    merit: float
    x: np.ndarray
    glasses: dict[int, str]


def escape_residual(x, centers, spans, height):
    """已访问局部解处的高斯残差及梯度，距离按各变量的扰动尺度归一。"""
    displacement = (x-centers)/spans
    residual = height*np.exp(-.5*np.sum(displacement**2,axis=1))
    return residual,-residual[:,None]*displacement/spans


def _local_task(problem: Problem, x0: np.ndarray, glasses: dict[int, str], iterations: int, seconds: float,
                should_cancel: Callable[[], bool] | None = None, centers=(), height=1.) -> dict[str, Any] | None:
    """从 x0、换好的玻璃出发跑一次局部优化；起点写不进或算不出（BAD_ARGS、VALUE_NOT_APPLIED）或换料不受支持时返回 None。
    主进程与 worker 共用。
    One local run from x0 with the given glasses; None when the start cannot be applied or computed, or the substitution
    is refused."""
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
    """worker 进程：内核单线程（并行已在进程这一层），载入主进程 pickle 过来的整份 Problem（含只在内存里的变量与换料）。"""
    import pickle

    from numba import set_num_threads

    global _WORKER
    set_num_threads(1)
    _WORKER = pickle.loads(blob)


def _worker_task(x0: np.ndarray, glasses: dict[int, str], iterations: int, seconds: float, centers=(), height=1.) -> dict[str, Any] | None:
    # SaosError 的构造参数跨进程 pickle 不回来，换成文字由主进程再抛
    try:
        return _local_task(_WORKER, x0, glasses, iterations, seconds, centers=centers, height=height)
    except SaosError as exc:
        return {"error": f"{exc.code}: {exc}"}


def search(problem: Problem, kind: str, *, max_seconds: float, substitutes: dict[int, list[str]],
           should_cancel: Callable[[], bool] | None = None, on_progress: Callable[[dict[str, Any]], None] | None = None,
           seed: int | None = None, local_iterations: int = 40, rel: float | None = None,
           checkpoint_s: float | None = None, workers: int = 1) -> dict[str, Any]:
    """Hammer（hammer）、多起点全局搜索（global）或逃逸函数搜索（escape），到 max_seconds 或取消为止。substitutes 为 {面: 可换的牌号}。
    每隔 checkpoint_s（默认 budget.checkpoint_interval）记一个检查点（最好的 merit 与它出现的时刻 best_at_s）；给了 rel 时，
    两个检查点之间有新系统试完、而最好的 merit 相对下降不到 rel，就提前停（stopped_by="stalled"）。
    workers > 1 时，第一次局部优化之后的候选在 spawn 进程池里并行试（每个 worker 一份 pickle 的 Problem，内核单线程），
    每个候选从提交时的最好解扰动出发；结果到达的顺序不定，同一个 seed 不再能复现。
    返回 best（后端已是这个解）、kept（全局搜索最好的若干个）、checkpoints 与统计。
    Hammer, multi-start or escape-function search until max_seconds or a cancel; substitutes maps surfaces to replaceable glasses. A checkpoint
    every checkpoint_s records the best merit and when it was found; with rel, the run stops early when systems finished
    since the last checkpoint gained less than rel relative to it. With workers > 1 the candidates after the first local
    run are tried in a spawned process pool; results arrive in any order, so a seed no longer reproduces the run."""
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
        """记一个试完的系统：更新最好解、检查点与进度，返回停止原因。/ Record one finished system; returns why to stop."""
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
            # 回调导出的完整镜头必须与所报告的最好评价函数值对应，包含换料结果。
            if math.isfinite(best.merit):
                problem.apply(best.x, best.glasses)
            on_progress({"merit": merit, "systems": systems, "elapsed_s": round(elapsed, 1), "best_at_s": best_at_s})
        return reason

    def halted() -> str | None:
        if should_cancel is not None and should_cancel():
            return "cancel"
        return "timeout" if time.monotonic() > deadline else None

    pool = None
    try:
        if workers > 1 and stopped_by is None:
            import multiprocessing
            import pickle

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
        if pool is not None:
            # worker 只在内存里计算、不写文件：直接终止，取消后不再占核
            pool.terminate()
            pool.join()
        # 后端停在最好解；一个可行解都没有时回到起点
        final = best if math.isfinite(best.merit) else Candidate(math.inf, start_x, dict(start_glass))
        problem.apply(final.x, final.glasses)
    return {"best": final, "kept": kept, "systems": systems, "initial_merit": initial_merit, "stopped_by": stopped_by,
            "elapsed_s": round(time.monotonic() - started, 3), "seed": seed, "start_glass": start_glass,
            "best_at_s": best_at_s, "checkpoints": checkpoints, "workers": workers if pool is not None else 1}


def _keep_signs(problem: Problem, base: np.ndarray, x: np.ndarray) -> np.ndarray:
    """扰动后的正厚度不翻成负值或零：最多缩到原来的 20%。/ A positive thickness stays positive: at most down to 20%."""
    out = x.copy()
    for j, key in enumerate(problem.keys):
        if key.endswith((".thickness", ".semi_diameter")) and base[j] > 0:
            out[j] = max(out[j], 0.2 * base[j])
        lo_hi = problem.bounds[j]
        if lo_hi is not None:
            out[j] = min(max(out[j], lo_hi[0]), lo_hi[1])
    return out
