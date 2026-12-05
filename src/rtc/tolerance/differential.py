"""局部公差模型。残差的欧氏范数是评价量，平方范数的二阶展开对应 TOR 的 RMS 公式。"""

from dataclasses import dataclass

import numpy as np

from ..adtrace import system_with_variables, trace_ad
from ..trace import trace


def _vector(values, name):
    result = np.asarray(values, dtype=float)
    if result.ndim != 1 or not result.size or not np.isfinite(result).all():
        raise ValueError(f"{name} must be a nonempty finite vector")
    return result


@dataclass(frozen=True)
class DifferentialModel:
    """各系数对应实际扰动单位。补偿量是相对名义处方的增量，名义点保持原焦位。"""

    nominal: float
    linear: np.ndarray
    quadratic: np.ndarray
    compensation: np.ndarray

    def _terms(self, offsets):
        offsets = np.asarray(offsets, dtype=float)
        if offsets.ndim == 0 or offsets.shape[-1] != self.linear.size or not np.isfinite(offsets).all():
            raise ValueError("one finite offset per tolerance is required")
        return offsets @ self.linear, np.einsum("...i,ij,...j->...", offsets, self.quadratic, offsets)

    def predict(self, offsets):
        """单组灵敏度或整批 Monte Carlo 试样的预测值，不再追光线。"""
        linear, quadratic = self._terms(offsets)
        energy = self.nominal**2 + linear + quadratic
        roundoff = 16 * np.finfo(float).eps * (self.nominal**2 + abs(linear) + abs(quadratic))
        if np.any(energy < -roundoff):
            raise ValueError("quadratic approximation left the nonnegative squared-criterion domain")
        return np.sqrt(np.maximum(energy, 0.))

    def taylor(self, offsets, order=2):
        """评价量本身的一或二阶 Taylor 值。零范数处通常不可微。"""
        if self.nominal == 0:
            raise ValueError("RMS Taylor derivatives at a zero norm are undefined")
        if order not in (1, 2):
            raise ValueError("only first and second order are supported")
        linear, quadratic = self._terms(offsets)
        first = linear / (2 * self.nominal)
        second = (quadratic - first**2) / (2 * self.nominal)
        return self.nominal + first + (second if order == 2 else 0.)

    def sensitivity(self, lower, upper):
        """每个公差两端的评价量相对于名义值的变化，列顺序为下限、上限。"""
        lower, upper = _vector(lower, "lower"), _vector(upper, "upper")
        if lower.shape != self.linear.shape or upper.shape != lower.shape or np.any(lower > upper):
            raise ValueError("one ordered interval per tolerance is required")
        return np.column_stack((self.predict(np.diag(lower)), self.predict(np.diag(upper)))) - self.nominal

    def allocate(self, budget, weights=None):
        """按权重分摊独立项退化量的 RSS 预算。返回各轴达到份额的最小对称半宽。"""
        if not np.isfinite(budget) or budget <= 0:
            raise ValueError("budget must be positive and finite")
        weights = np.ones_like(self.linear) if weights is None else _vector(weights, "weights")
        if weights.shape != self.linear.shape or (weights <= 0).any():
            raise ValueError("one positive weight per tolerance is required")
        shares = budget * weights / np.linalg.norm(weights)
        limits = []
        for slope, curvature, share in zip(self.linear, self.quadratic.diagonal(), shares):
            target = share * (2 * self.nominal + share)
            roots = np.roots([curvature, slope, -target])
            crossings = [abs(root.real) for root in roots if np.isreal(root)]
            if not crossings:
                raise ValueError("allocation target is unreachable along a tolerance axis")
            limits.append(min(crossings))
        return np.array(limits)


def build_differential(residual, steps, *, compensator_steps=(), jacobian=None):
    """用有量纲步长建立局部模型。回调接收先公差后补偿的增量，返回已加权的一维残差。

    可传入原点处残差 Jacobian（行对应残差）；缺省用中心差分。补偿矩阵采用最小范数解，
    消去一阶残差变化。二阶项沿相同补偿路径求取，包括混合偏导及非零名义残差的曲率。
    """
    steps = _vector(steps, "steps")
    comp_steps = np.asarray(compensator_steps, dtype=float)
    if comp_steps.ndim != 1:
        raise ValueError("compensator steps must be a vector")
    all_steps = np.r_[steps, comp_steps]
    if np.any(all_steps <= 0) or not np.isfinite(all_steps).all():
        raise ValueError("finite positive differentiation steps required")
    zero = np.zeros_like(all_steps)
    nominal = _vector(residual(zero), "nominal residual")

    def evaluate(offset):
        result = _vector(residual(offset), "residual")
        if result.shape != nominal.shape:
            raise ValueError("perturbations must preserve the residual sampling")
        return result

    central_diagonal = []
    if jacobian is None:
        columns = []
        for delta, step in zip(np.diag(all_steps), all_steps):
            plus, minus = evaluate(delta), evaluate(-delta)
            columns.append((plus - minus) / (2 * step))
            central_diagonal.append(nominal @ ((plus - nominal) + (minus - nominal)) / step**2)
        jacobian = np.column_stack(columns)
    else:
        jacobian = np.asarray(jacobian, dtype=float)
    if jacobian.shape != (nominal.size, zero.size) or not np.isfinite(jacobian).all():
        raise ValueError("invalid residual Jacobian")
    error = jacobian[:, :steps.size]
    control = jacobian[:, steps.size:]
    compensation = -np.linalg.lstsq(control, error, rcond=None)[0]
    directions = np.vstack((np.eye(steps.size), compensation)).T * steps[:, None]
    reduced = error + control @ compensation
    quadratic = reduced.T @ reduced
    for i, delta in enumerate(directions):
        if central_diagonal and not comp_steps.size:
            quadratic[i, i] += central_diagonal[i]
        else:
            curvature = (evaluate(delta) - nominal) + (evaluate(-delta) - nominal)
            quadratic[i, i] += nominal @ curvature / steps[i]**2
        for j, other in enumerate(directions[:i]):
            curvature = (evaluate(delta + other) - evaluate(delta - other)
                         - evaluate(-delta + other) + evaluate(-delta - other))
            quadratic[i, j] += nominal @ curvature / (4 * steps[i] * steps[j])
            quadratic[j, i] = quadratic[i, j]
    return DifferentialModel(float(np.linalg.norm(nominal)), 2 * nominal @ reduced, quadratic, compensation)


def row_differential(lens, rows, steps, criterion, *, compensators=(), compensator_steps=(), wavelengths=None):
    """用公差行施加扰动，按 Criterion 的加权残差建立局部模型；波长可逐行指定（µm）。"""
    from .perturb import perturb_many

    if criterion.higher_is_better:
        raise NotImplementedError("differential allocation requires a smaller-is-better residual norm")
    rows, compensators = list(rows), list(compensators)
    if len(rows) != len(steps) or len(compensators) != len(compensator_steps):
        raise ValueError("one differentiation step per tolerance row or compensator is required")
    all_rows = rows + compensators
    if wavelengths is None:
        wavelengths = np.full(len(all_rows), lens.active_wavelengths[lens.primary_wave - 1][0])
    wavelengths = _vector(wavelengths, "wavelengths")
    if len(wavelengths) != len(all_rows) or np.any(wavelengths <= 0):
        raise ValueError("one positive wavelength per input row is required")

    def residual(offset):
        return criterion.residuals(perturb_many(lens, zip(all_rows, offset, wavelengths)))

    return build_differential(residual, steps, compensator_steps=compensator_steps)


def spot_differential(system, variables, steps, px, py, *, compensators=(), compensator_steps=(), hx=0., hy=0.):
    """单一视场和波长的质心 RMS 点列，输入指定的有效光瞳点。像面坐标的一阶导数用 rtc AD。"""
    variables, compensators = list(variables), list(compensators)
    if len(steps) != len(variables) or len(compensator_steps) != len(compensators):
        raise ValueError("one differentiation step per variable or compensator is required")
    px, py = _vector(px, "px"), _vector(py, "py")
    if px.shape != py.shape or not np.isfinite([hx, hy]).all():
        raise ValueError("matching pupil coordinates and a finite field are required")
    all_variables = variables + compensators
    initial = np.array([v.value(system) for v in all_variables])
    image = system.items[-1].index
    scale = np.sqrt(px.size)

    def check(block):
        if block.error.any() or block.vig.any():
            raise ValueError("spot differential requires an unchanged, unvignetted ray bundle")

    def centered(values):
        return (values - values.mean(axis=-1, keepdims=True)) / scale

    def residual(offset):
        perturbed = system_with_variables(system, all_variables, initial + offset)
        rays = trace(perturbed, px, py, hx, hy)
        check(rays)
        return centered(np.stack([rays.x[:, -1], rays.y[:, -1]])).ravel()

    rays = trace_ad(system, px, py, all_variables, initial, hx, hy, surfaces=[image])
    check(rays)
    data = rays.at(image)
    jacobian = np.concatenate([centered(data[axis].d) for axis in ("x", "y")], axis=1).T
    return build_differential(residual, steps, compensator_steps=compensator_steps, jacobian=jacobian)
