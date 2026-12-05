"""快速调焦的参数计算。返回推荐值与其来源，保留输入镜头和编辑器的求解状态。"""

import copy
import operator
from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize_scalar
from scipy.special import roots_legendre

from . import solves
from .analysis.sampling import require_uniform_pupil, selection
from .analysis.wavefront import centroid_residual, wavefront_rays
from .system import OpticalSystem
from .trace import trace

_SPOT = {"SpotSizeRadial": slice(None), "SpotSizeXOnly": slice(0, 1), "SpotSizeYOnly": slice(1, 2)}
_ANGULAR = {"AngularRadial", "AngularXOnly", "AngularYOnly"}


@dataclass(frozen=True)
class Adjustment:
    """调节面、参数值（mm）、目标极小值的来源及对账状态。RMS 的单位依准则为 mm、弧度或波。"""

    surface: int
    value: float
    computed_by: str
    reconciled: bool
    rms_before: float | None = None
    rms_after: float | None = None


def _check_surfaces(lens):
    if len(lens.surfaces) < 3:
        raise ValueError("an image-space interval is required")
    if any(s.type == "NONSEQCO" for s in lens.surfaces) or lens.raw.get("MODE", "MODE SEQ").split()[-1] != "SEQ":
        raise NotImplementedError("Quick tools require sequential surfaces")


def _flat_interval(lens, surface):
    row = lens.surface(surface + 1)
    preceding = lens.surface(surface)
    return row.type == "STANDARD" and row.curvature == 0 and not row.has_pose and not preceding.after and not preceding.reverse_after


def _pupil():
    nodes, masses = roots_legendre(4)
    angle = (np.arange(8) + .5)*np.pi/4
    radius = np.sqrt((nodes+1)/2)[:, None]
    px, py = (radius*np.cos(angle)).ravel(), (radius*np.sin(angle)).ravel()
    pupil_weights = np.repeat(masses, len(angle))
    return px, py, pupil_weights


def _integration(lens):
    require_uniform_pupil(lens)
    fields, systems = selection(lens, 0, 0)
    primary = systems[lens.primary_wave]
    field_weights = [f[2] for f in primary.lens.fields]
    wave_weights = [wave[1] for wave in primary.lens.active_wavelengths]
    if any(not np.isfinite(w) or w < 0 for w in field_weights + wave_weights) or min(sum(field_weights), sum(wave_weights)) <= 0:
        raise ValueError("expected nonnegative field and wavelength weights with nonzero sums")
    return fields, systems, field_weights, wave_weights


def _spot_focus(lens, criterion, centroid):
    fields, systems, field_weights, wave_weights = _integration(lens)
    primary = systems[lens.primary_wave]
    px, py, pupil_weights = _pupil()
    numerator = denominator = squared_before = total_weight = 0.
    axes = _SPOT[criterion]
    for f, hx, hy in fields:
        if field_weights[f-1] == 0:
            continue
        positions, slopes, weights = [], [], []
        for w, system in systems.items():
            if not wave_weights[w-1] and w != lens.primary_wave:
                continue
            rays = trace(system, np.r_[0., px], np.r_[0., py], hx, hy)
            if rays.error.any() or np.any(rays.n[:, -2] == 0.):
                raise NotImplementedError("focus integration with missing or grazing rays")
            pos = np.column_stack((rays.x[:, -1], rays.y[:, -1]))[:, axes]
            slope = np.column_stack((rays.l[:, -2], rays.m[:, -2]))[:, axes] / rays.n[:, -2, None]
            if w == lens.primary_wave:
                reference_pos, reference_slope = pos[0], slope[0]
            positions.append(pos[1:])
            slopes.append(slope[1:])
            weights.append(wave_weights[w-1]*pupil_weights)
        pos, slope, weight = np.concatenate(positions), np.concatenate(slopes), np.concatenate(weights)
        if centroid:
            reference_pos = np.average(pos, axis=0, weights=weight)
            reference_slope = np.average(slope, axis=0, weights=weight)
        delta_slope = slope-reference_slope
        delta_pos = pos-reference_pos
        total_weight += field_weights[f-1]*np.sum(weight)
        squared_before += field_weights[f-1]*np.sum(weight[:, None]*delta_pos**2)
        numerator += field_weights[f-1]*np.sum(weight[:, None]*delta_slope*delta_pos)
        denominator += field_weights[f-1]*np.sum(weight[:, None]*delta_slope**2)
    if not np.isfinite(denominator) or denominator <= 0:
        raise ValueError("the selected spot coordinate has no focus sensitivity")
    item = primary.items[-2]
    rms_before = np.sqrt(squared_before/total_weight)
    rms_after = np.sqrt(max(0., squared_before-numerator**2/denominator)/total_weight)
    return Adjustment(item.index, float(item.thickness-numerator/denominator), "rtc.gaussian_spot_minimum", False, rms_before, rms_after)


def _merit(lens, target, criterion, centroid, pupil):
    px, py, pupil_weights = pupil
    fields, systems, field_weights, wave_weights = _integration(lens)
    wavefront = criterion == "RMSWavefront"
    angular = criterion in _ANGULAR
    axis = slice(0, 1) if criterion.endswith("XOnly") else slice(1, 2) if criterion.endswith("YOnly") else slice(None)
    total = 0.
    for f, hx, hy in fields:
        if not field_weights[f-1]:
            continue
        samples, directions, wave_numbers, weights = [], [], [], []
        for w, system in systems.items():
            if not wave_weights[w-1] and w != lens.primary_wave:
                continue
            rays = trace(system, np.r_[0., px], np.r_[0., py], hx, hy)
            if np.any((rays.error != 0) & (np.abs(rays.error) <= target)):
                return np.inf
            k = rays.surface_index.index(target)
            if wavefront:
                raw = wavefront_rays(system, px, py, hx, hy, primary=True, experimental=True, ignore_apertures=True)
                if not np.all(np.isfinite(raw)):
                    return np.inf
                samples.append(raw-np.average(raw, weights=pupil_weights))
                directions.append(np.column_stack((rays.l[1:, k], rays.m[1:, k])))
                wave_numbers.append(np.full(len(px), w))
            else:
                if angular:
                    if np.any(rays.n[:, k] == 0):
                        return np.inf
                    raw = np.arctan(np.column_stack((rays.l[:, k], rays.m[:, k])) / rays.n[:, k, None])
                else:
                    raw = np.column_stack((rays.x[:, k], rays.y[:, k]))
                samples.append(raw[1:, axis])
                if w == lens.primary_wave:
                    reference = raw[0, axis]
            weights.append(wave_weights[w-1]*pupil_weights)
        data, wt = np.concatenate(samples), np.concatenate(weights)
        if wavefront:
            if centroid:
                data = centroid_residual(data, np.vstack(directions), wt, np.concatenate(wave_numbers))
            squared = data**2
        else:
            center = np.average(data, weights=wt, axis=0) if centroid else reference
            squared = np.sum((data-center)**2, axis=1)
        total += field_weights[f-1]*np.average(squared, weights=wt)
    return total / sum(field_weights)


def _minimum(lens, surface, parameter, target, criterion, centroid):
    if any(row.op != "MOFF" for row in lens.mce):
        raise NotImplementedError("parameter adjustment with active multi-configuration operands")
    working = copy.deepcopy(lens)
    working.surface(surface).solves.pop(parameter.lower(), None)
    dependent = [(row, col, solve) for row in working.surfaces for col, solve in sorted(row.solves.items(), key=lambda pair: solves.column_order(pair[0]))
                 if solve.kind not in ("Fixed", "Variable")]
    for row, _, solve in dependent:
        if issue := solves.recompute_issue(working, row.index, solve):
            raise NotImplementedError(issue)
    pupil = _pupil()
    radii = parameter == "Radius"
    attr = "curvature" if radii else "thickness"
    adjusted = working.surface(surface)
    start = getattr(adjusted, attr)
    if not np.isfinite(start):
        raise ValueError("cannot adjust an infinite spacing")
    scale = max(abs(start), 1e-3 if radii else 1.)

    def objective(offset):
        setattr(adjusted, attr, start+scale*offset)
        for row, col, solve in dependent:
            value = solves.evaluate(working, working.current_config, row.index, col, solve, lambda: OpticalSystem(working))
            solves.apply(row, col, value)
        return _merit(working, target, criterion, centroid, pupil)

    center = objective(0.)
    if not np.isfinite(center):
        raise ValueError("the starting rays do not reach the evaluation surface")
    step = .025
    left, right = objective(-step), objective(step)
    if left == center == right:
        value = (np.inf if start == 0 else 1/start) if radii else start
        return Adjustment(surface, value, "rtc.stationary_sample", False, np.sqrt(center), np.sqrt(center))
    if left >= center and right >= center:
        lo, hi = -step, step
    else:
        step = step if right < left else -step
        prev, current = 0., step
        value = min(left, right)
        for _ in range(26):
            following = current + 1.6*(current-prev)
            next_value = objective(following)
            if next_value >= value:
                lo, hi = sorted((prev, following))
                break
            prev, current, value = current, following, next_value
        else:
            raise ValueError("unable to bracket a finite local RMS minimum")
    fit = minimize_scalar(objective, bounds=(lo, hi), method="bounded", options={"xatol": 1e-11, "maxiter": 90})
    if not fit.success or not np.isfinite(fit.fun):
        raise ValueError("RMS parameter search failed")
    parameter_value = start + scale*fit.x
    if radii:
        parameter_value = np.inf if parameter_value == 0 else 1/parameter_value
    method = "wavefront" if criterion == "RMSWavefront" else "angular" if criterion in _ANGULAR else "spot"
    return Adjustment(surface, float(parameter_value), f"rtc.gaussian_{method}_minimum", False, np.sqrt(center), np.sqrt(fit.fun))


def quick_focus(lens, criterion="SpotSizeRadial", *, centroid=True):
    """复色 RMS 最小值的像前厚度（mm）；各场以质心或主波长主光线为参考。
    四个高斯环、每环八个方位积分。返回的数值优化极小值与 OpticStudio 实际停机点有残差。
    波前按各波长去活塞，以各自波数为单位；质心参考还拟合出共同的倾斜项。
    """
    _check_surfaces(lens)
    if criterion not in _SPOT.keys() | {"RMSWavefront"} or not isinstance(centroid, (bool, np.bool_)):
        raise ValueError("expected a focus criterion and a boolean centroid flag")
    image = lens.surfaces[-1].index
    fields = lens.raw.get("FTYP", "").split()
    if len(fields) > 7 and int(fields[7]):
        raise NotImplementedError("afocal Quick Focus reference")
    if criterion in _SPOT and _flat_interval(lens, image-1):
        return _spot_focus(lens, criterion, centroid)
    return _minimum(lens, image-1, "Thickness", image, criterion, centroid)


def quick_adjust(lens, surface, parameter, criterion, *, evaluate_surface=None):
    """指定后续面处复色质心 RMS 的局部极小值。半径、厚度以 mm 计；角度在评价面折射之后按双轴方向角计算。
    搜索量为曲率或厚度，重算下游求解。除平面间隔的角度不变量之外，数值极小值尚未与商业工具的停机点对账。
    """
    _check_surfaces(lens)
    image = lens.surfaces[-1].index
    target = image if evaluate_surface is None else operator.index(evaluate_surface)
    surface = operator.index(surface)
    if not 1 <= surface < target <= image or parameter not in ("Thickness", "Radius") or criterion not in _SPOT.keys() | _ANGULAR:
        raise ValueError("invalid adjust or evaluation surface, parameter or criterion")
    if parameter == "Thickness" and surface == image-1 and _flat_interval(lens, surface):
        if criterion in _SPOT:
            return _spot_focus(lens, criterion, True)
        adjusted = lens.surface(surface)
        if adjusted.solves.get("thickness") or lens.cell("THIC", surface, lens.current_config):
            raise NotImplementedError("angular thickness adjustment with a solve or configuration cell")
        fields = lens.raw.get("FTYP", "").split()
        if len(fields) > 7 and int(fields[7]):
            raise NotImplementedError("afocal selection among equally optimal spacings")
        return Adjustment(surface, adjusted.thickness, "rtc.plane_angle_invariance", True)
    return _minimum(lens, surface, parameter, target, criterion, True)
