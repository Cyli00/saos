"""公差评价函数，按视场权重和复色瞳采样合并。"""

import copy
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from ..analysis.sampling import field_xy
from ..analysis.scan import LensSource
from ..registry import OPERANDS
from ..trace import trace
from .diffraction import diffraction_axes
from .mtf import geometric_axes


class RayFailure(ValueError):
    """准则采样中有光线未到达像面。"""


@lru_cache(maxsize=20)
def _pupil(rings):
    nodes, weights = np.polynomial.legendre.leggauss(rings)
    angles = np.pi/2 - (np.arange(2*rings) + .5) * np.pi/rings
    radii = np.sqrt((1+nodes)/2)[:, None]
    return (radii*np.cos(angles)).ravel(), (radii*np.sin(angles)).ravel(), np.repeat(weights, 2*rings)


@dataclass(frozen=True)
class Criterion:
    kind: str = "spot"
    sampling: int = 3
    fields: str = "user"
    frequency: float = 30.
    merit: object = None

    def __post_init__(self):
        if self.kind not in ("spot", "spot_x", "spot_y", "wavefront", "boresight", "merit",
                             "mtf_average", "mtf_sagittal", "mtf_tangential",
                             "geometric_mtf_average", "geometric_mtf_sagittal", "geometric_mtf_tangential"):
            raise ValueError("unknown tolerance criterion")
        if not isinstance(self.sampling, int) or not 1 <= self.sampling <= (6 if self.higher_is_better else 20):
            raise ValueError("invalid tolerance criterion sampling")
        if self.fields not in ("user", "y", "xy") or not np.isfinite(self.frequency) or self.frequency < 0:
            raise ValueError("invalid tolerance fields or frequency")

    @property
    def higher_is_better(self):
        return "mtf_" in self.kind

    def _source(self, lens):
        if self.fields == "user" or self.kind in ("merit", "boresight"):
            return LensSource(lens)
        if np.any(lens.vignetting):
            raise ValueError("vignetted tolerancing requires user-defined fields")
        view = copy.deepcopy(lens)
        extent = max(np.hypot(x, y) for x, y, _ in view.fields)
        scale = (-1., -.7, .7, 1.)
        view.fields = [(0., 0., 4. if self.fields == "xy" else 2.)] + [(0., k*extent, 1.) for k in scale]
        if self.fields == "xy":
            view.fields.extend((k*extent, 0., 1.) for k in scale)
        view.vignetting = []
        view.num_fields = len(view.fields)
        return LensSource(view)

    def residuals(self, lens):
        source = self._source(lens)
        view = source.lens_view()
        if self.kind == "merit":
            if self.merit:
                return np.array([self.merit(lens)])
            from saos.backend.rtc import RtcBackend

            value = RtcBackend.from_lens(lens, recompute=False).merit_value()
            if not np.isfinite(value):
                raise RayFailure("merit function could not be evaluated")
            return np.array([value])
        if self.kind == "boresight":
            return np.array([OPERANDS.evaluate("BSER", source, 0, view.primary_wave, [])])
        system = source.system(view.primary_wave)
        weights = np.array([w for _, _, w in view.fields])
        if min(weights) < 0 or sum(weights) <= 0:
            raise ValueError("tolerance criterion requires positive total field weight")
        residuals = []
        for i, fw in enumerate(weights / sum(weights), 1):
            if not fw:
                continue
            hx, hy = field_xy(system, i)
            if self.kind.startswith("spot"):
                x, y, mass = _pupil(self.sampling)
                points, doses = [], []
                for w, (_, weight) in enumerate(view.active_wavelengths, 1):
                    if not weight:
                        continue
                    s = source.system(w)
                    rays = trace(s, x, y, hx, hy)
                    if np.any(rays.error):
                        raise RayFailure("a tolerance criterion ray failed")
                    points.append(np.column_stack((rays.x[:, -1], rays.y[:, -1])))
                    doses.append(weight * mass * s.pupil_weight(x, y))
                p, dose = np.vstack(points), np.concatenate(doses)
                delta = p - np.average(p, axis=0, weights=dose)
                if self.kind != "spot":
                    delta = delta[:, [0 if self.kind == "spot_x" else 1]]
                residuals.extend((delta * np.sqrt(fw*dose/dose.sum())[:, None]).ravel())
            elif self.kind == "wavefront":
                v = OPERANDS.evaluate("RWCE", source, self.sampling, 0, [hx, hy])
                residuals.append(np.sqrt(fw)*v)
            else:
                axes = geometric_axes if self.kind.startswith("geometric_") else diffraction_axes
                sagittal, tangential = axes(source, i, self.frequency, self.sampling)
                v = {"average": (sagittal+tangential)/2, "sagittal": sagittal,
                     "tangential": tangential}[self.kind.rsplit("_", 1)[1]]
                residuals.append(np.sqrt(fw)*(1-v))
        return np.asarray(residuals)

    def __call__(self, lens):
        v = float(np.linalg.norm(self.residuals(lens)))
        return 1-v if self.higher_is_better else v
