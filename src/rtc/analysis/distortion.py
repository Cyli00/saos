"""网格畸变；参考视场附近的四条主光线给出方向斜率到局部像面的线性映射。"""

from __future__ import annotations

import operator
from dataclasses import dataclass

import numpy as np

from ..registry import register
from .fieldcurve import _chief, smia_rectangles
from .sampling import field_xy, selection


def _scale(system):
    scale = np.asarray(system._field_scale())
    if system.lens.field_type != "ANGLE":
        raise NotImplementedError("grid distortion requires angular fields")
    if np.any(scale == 0) or scale.max() >= 90:
        raise ValueError("grid distortion requires nonzero field scales below 90 degrees")
    return scale


def _ref_field(system, ref):
    return np.asarray(field_xy(system, ref) if ref else (0., 0.))


def _matrix(system, h):
    if system.has_pose:
        raise NotImplementedError("grid distortion on posed systems: the finite-difference ABCD reference exceeds the recorded precision")
    scale = _scale(system)
    q = np.tan(np.radians(h*scale))
    corners = np.array([[1, 1], [-1, 1], [-1, -1], [1, -1]])
    p = np.degrees(np.arctan(q + scale.max()*1e-7*corners))/scale
    v = _chief(system, *p.T)
    t = np.tan(np.radians(p*scale))
    return np.column_stack((((v[0]-v[1])+(v[3]-v[2]))/(2*(t[0, 0]-t[1, 0])),
                            ((v[0]-v[3])+(v[1]-v[2]))/(2*(t[0, 1]-t[2, 1]))))


def _projection(system, ref, fields, matrix):
    scale = _scale(system)
    origin = _chief(system, *ref)
    q = np.tan(np.radians(fields*scale))-np.tan(np.radians(ref*scale))
    expected = q @ matrix.T
    actual = _chief(system, *fields.T)-origin
    return actual, expected


def _radial(actual, expected, absolute):
    distance = np.linalg.norm(expected, axis=-1)
    delta = np.sign(np.linalg.norm(actual, axis=-1)-distance)*np.linalg.norm(actual-expected, axis=-1)
    if absolute:
        return delta
    return np.divide(100*delta, distance, out=np.zeros_like(delta), where=distance != 0)


@dataclass(frozen=True)
class GridDistortion:
    angles: np.ndarray
    reference: np.ndarray
    actual: np.ndarray
    matrix: np.ndarray
    percent: np.ndarray
    smia_tv: float


def grid_distortion(lens, *, wave=None, ref_field=0, grid_number=5, aspect=1., field_width=0.):
    """返回共轴系统网格的物方角度、相对参考点的预期/实际局部像高（mm）、畸变百分比和 SMIA-TV。"""
    _, systems = selection(lens, 0, lens.primary_wave if wave is None else wave)
    if len(systems) != 1:
        raise ValueError("grid distortion requires one wavelength")
    s, = systems.values()
    h = _ref_field(s, ref_field)
    scale = _scale(s)
    limit = operator.index(grid_number)+1
    if not 1 <= limit <= 512 or not np.isfinite([aspect, field_width]).all() or aspect <= 0 or not 0 <= field_width < 180:
        raise ValueError("invalid distortion grid size, width or aspect")
    half = np.tan(np.radians(field_width/2)) if field_width else np.tan(np.radians(scale.max())) / np.hypot(1., aspect)
    u = np.arange(-limit, limit+1)*(half/limit)
    q = np.stack(np.meshgrid(u, u*aspect, indexing="ij"), axis=-1) + np.tan(np.radians(h*scale))
    shape = q.shape
    angles = np.degrees(np.arctan(q))
    angles[limit, limit] = h*scale
    matrix = _matrix(s, h)
    actual, expected = _projection(s, h, angles.reshape(-1, 2)/scale, matrix)
    actual, expected = actual.reshape(shape), expected.reshape(shape)
    return GridDistortion(angles, expected, actual, matrix, _radial(actual, expected, False),
                          float(smia_rectangles(s, h*scale, half, aspect)[0]))


@register("SMIA", summary="SMIA-TV 畸变百分比；Int1 参考场，Int2 波长，Data1/2 全宽、全高", reconciled=True)
def _smia(request):
    s = request.system(request.int2)
    scale = _scale(s)
    x, y = request.data[:2]
    if x == y == 0:
        half = np.full(2, np.tan(np.radians(scale.max())) / np.sqrt(2))
    elif 0 < x < 180 and y > 0:
        half = np.tan(np.radians(x/2))*np.array([1., y/x])
    else:
        raise ValueError("SMIA requires positive field dimensions or two zeros")
    # 操作数把参考视场的度数直接加到斜率网格上，宽度才取半角正切。
    ref = _ref_field(s, request.int1)*scale
    return float(smia_rectangles(s, ref, half[0], half[1]/half[0])[0])


@register("ABCD", summary="网格畸变线性映射矩阵；Int1 参考场，Int2 波长，Data1=0…3")
def _abcd(request):
    item = request.data[0]
    if not item.is_integer() or not 0 <= item < 4:
        raise ValueError("ABCD data selector must be 0–3")
    s = request.system(request.int2)
    return _matrix(s, _ref_field(s, request.int1)).ravel()[int(item)]


@register("DISG", summary="广义畸变；Int1 参考视场，Int2 波长（负数给 mm），Data1/2 归一化视场")
def _disg(request):
    s = request.system(abs(request.int2))
    h = _ref_field(s, request.int1)
    actual, expected = _projection(s, h, np.asarray(request.data[:2])[None, :], _matrix(s, h))
    return _radial(actual, expected, request.int2 < 0)[0]


@register("DISA", summary="指定 ABCD 矩阵的畸变；Int1 参考场，Int2 波长，Data1–6 分量、视场、A/B/C/D", reconciled=True)
def _disa(request):
    s = request.system(request.int2)
    mode, f = request.data[:2]
    if mode not in (0, 1, 2) or not f.is_integer():
        raise ValueError("invalid distortion component or field")
    h = _ref_field(s, request.int1)
    actual, expected = _projection(s, h, _ref_field(s, int(f))[None, :], np.asarray(request.data[2:]).reshape(2, 2))
    if mode == 0:
        return _radial(actual, expected, False)[0]
    k = int(mode)-1
    return 100*(actual[0, k]-expected[0, k])/expected[0, k] if expected[0, k] else 0.


@register("DIMX", summary="相对轴上的畸变绝对值；Int1 视场，Int2 波长，Data1=1 给 mm", reconciled=True)
def _dimx(request):
    s = request.system(request.int2)
    ref = np.zeros(2)
    f = request.int1 or max(range(1, len(s.lens.fields)+1), key=lambda n: np.hypot(*s.lens.fields[n-1][:2]))
    h = _ref_field(s, f)
    if request.data[0] not in (0, 1):
        raise ValueError("Absolute must be 0 or 1")
    actual, expected = _projection(s, ref, h[None, :], _matrix(s, ref))
    return abs(_radial(actual, expected, bool(request.data[0]))[0])


@register("DISC", summary="校准 F-θ 最大畸变；Int2 波长，Data1=1 给 mm", reconciled=True)
def _disc(request):
    if request.int1 or request.data[0] not in (0, 1):
        raise ValueError("require unused Int1 and Absolute 0 or 1")
    system = request.system(request.int2)
    angle = np.radians(_scale(system)[1])*np.arange(101)/100
    height = np.linalg.norm(_chief(system, 0., np.arange(101)/100)-_chief(system, 0., 0.), axis=1)
    ref = angle*(angle@height)/(angle@angle)
    error = height[1:]-ref[1:]
    return np.max(np.abs(error if request.data[0] else 100*error/ref[1:]))
