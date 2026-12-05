"""双眼结构的水平会聚角和垂直偏差角。"""

from copy import deepcopy
from functools import partial
from numbers import Integral

import numpy as np
from scipy.optimize import root

from .. import solves
from ..registry import register
from ..system import OpticalSystem
from ..trace import aperture_clipped, trace


def _configured_eye(lens, config, wave, glasses):
    eye = deepcopy(lens.configured(config))
    number = config if eye.num_configs > 1 else 1
    for surface in sorted(eye.surfaces, key=lambda s: s.index):
        solve = surface.solves.get("thickness")
        if solve is None or solve.kind != "MarginalRayHeight":
            continue
        if solve.zone:
            raise NotImplementedError("biocular analysis requires a paraxial marginal height solve for MAZH")
        if eye.cell("THIC", surface.index, number) is not None:
            raise NotImplementedError("a multi-configuration thickness cannot also have a marginal height solve")
        issue = solves.recompute_issue(eye, surface.index, solve)
        if issue:
            raise NotImplementedError(issue)
        thickness = solves.evaluate(eye, number, surface.index, "thickness", solve,
                                    lambda: OpticalSystem(eye, config=number, glasses=glasses))
        solves.apply(surface, "thickness", thickness)

    if not 1 <= wave <= len(eye.active_wavelengths):
        raise ValueError("wavelength outside the eye configuration")
    return _StopImagePath(eye, eye.active_wavelengths[wave - 1][0], number, glasses)


class _StopImagePath(OpticalSystem):
    def __init__(self, lens, wavelength, config, glasses):
        super().__init__(lens, wavelength, config=config, glasses=glasses)
        if self.stop is None or self.stop + 1 == len(self.items):
            raise ValueError("biocular analysis requires a stop before the image")
        stop = self.items[self.stop]
        if aperture_clipped(stop, 0.0, 0.0):
            raise ValueError("biocular chief ray is vignetted at the stop")
        self.start_z = stop.vertex_z
        self.start_sign = stop.sign
        self.start_index = stop.n_after
        self.items = self.items[self.stop + 1:]
        self.stop = None

    def n_before(self, k):
        return self.start_index if k == 0 else super().n_before(k)

    def image_point(self, slopes):
        direction = np.array([*slopes, 1.0])
        direction *= self.start_sign / np.linalg.norm(direction)
        ray = trace(self, 0.0, 0.0, start=(0.0, 0.0, self.start_z, direction))
        if ray.error[0] or ray.vig[0]:
            raise ValueError("biocular chief ray is lost or vignetted")
        return np.array([ray.x[0, -1], ray.y[0, -1]])


def biocular_angles(lens, left, right, x, y, *, wave=0, direction_cosines=False, glasses=None):
    """从左右光阑中心看同一像面坐标，返回水平、垂直方向的右减左角差（mrad）。

    left、right 为原始处方的结构编号，wave 为波长编号（0 取主波长）。x、y 默认是相对光阑轴的
    投影角（度），direction_cosines=True 时是单位方向矢量的两个横向分量。
    """
    if lens.num_configs < 2:
        raise NotImplementedError("biocular analysis requires access to two configurations of the original prescription")
    if any(not isinstance(i, Integral) or not 1 <= i <= lens.num_configs for i in (left, right)):
        raise ValueError("eye configuration outside the prescription")
    if not isinstance(wave, Integral) or wave < 0:
        raise ValueError("wave must be a nonnegative integer")
    field = np.array([x, y], dtype=float)
    if not np.all(np.isfinite(field)):
        raise ValueError("biocular field must be finite")
    if direction_cosines:
        length_squared = np.dot(field, field)
        if length_squared >= 1:
            raise ValueError("biocular direction must have a forward axial component")
        slopes = field / np.sqrt(1 - length_squared)
    else:
        if np.any(np.abs(field) >= 90):
            raise ValueError("biocular field angles must be between -90 and 90 degrees")
        slopes = np.tan(np.radians(field))
    wavelength = wave or lens.primary_wave
    left_eye = _configured_eye(lens, left, wavelength, glasses)
    right_eye = _configured_eye(lens, right, wavelength, glasses)
    target = left_eye.image_point(slopes)
    solution = root(lambda trial: right_eye.image_point(trial) - target, slopes, options={"maxfev": 80, "xtol": 1e-12})
    if not np.all(np.isfinite(solution.fun)) or np.max(np.abs(solution.fun)) > 1e-9:
        raise ValueError("right eye chief ray did not converge on the left eye image point")
    return 1000 * (np.arctan(solution.x) - np.arctan(slopes))


def _operand(request, component):
    if min(request.int1, request.int2) < 1:
        raise ValueError("BIOC and BIOD require positive left and right configuration numbers")
    wave, cosine, x, y = request.data[:4]
    if not np.isfinite(cosine):
        raise ValueError("direction cosine selector must be finite")
    if not wave.is_integer():
        raise ValueError("wave must be an integer")
    wave = request.wave(int(wave))
    return biocular_angles(request.lens, request.int1, request.int2, x, y, wave=wave,
                           direction_cosines=bool(cosine), glasses=request.system(wave).glasses)[component]


for _component, _name in enumerate(("BIOC", "BIOD")):
    register(_name, summary="双眼会聚或垂直偏差角（mrad）；Int1/2 左右结构，Data1–4 波长、余弦开关、X、Y", reconciled=True)(
        partial(_operand, component=_component))
