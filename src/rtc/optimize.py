from __future__ import annotations

import numpy as np

from .adtrace import Variable, trace_ad, variables_from_lens
from .system import OpticalSystem
from .trace import trace


class Design:

    def __init__(self, system: OpticalSystem, variables: list[Variable] | None = None,
                 rays=None, mode: str = "transverse"):
        self.system = system
        self.variables = list(variables) if variables is not None else variables_from_lens(system)
        if rays is None:
            rays = [(0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.7, 0.7)]
        self.rays = [tuple(float(x) for x in r) for r in rays]
        if mode not in ("transverse", "wavefront", "both"):
            raise ValueError(f"未知残差模式 {mode}")
        self.mode = mode


    def values(self) -> np.ndarray:
        return np.array([v.value(self.system) for v in self.variables], dtype=float)

    def labels(self) -> list[str]:
        return [v.label(self.system) for v in self.variables]


    def _columns(self, tracer):
        rays = np.asarray(self.rays, dtype=float)
        rays = rays[(rays[:, 2] != 0.0) | (rays[:, 3] != 0.0)]
        if not len(rays):
            raise ValueError("rays 里至少要有一条非主光线")
        fields, row = np.unique(rays[:, :2], axis=0, return_inverse=True)
        chief = np.ravel(row) + len(rays)
        ordinary = np.arange(len(rays))
        zero = np.zeros(len(fields))
        got = tracer(np.r_[rays[:, 2], zero], np.r_[rays[:, 3], zero], np.r_[rays[:, 0], fields[:, 0]], np.r_[rays[:, 1], fields[:, 1]])
        columns = []
        if self.mode in ("transverse", "both"):
            columns += [got["x"][ordinary] - got["x"][chief], got["y"][ordinary] - got["y"][chief]]
        if self.mode in ("wavefront", "both"):
            path = got["opl"] + got["phase"]
            columns.append(path[ordinary] - path[chief])
        return columns

    def residual(self, theta) -> np.ndarray:
        system, image = self.system_with(theta), self.system.items[-1].index
        columns = self._columns(lambda px, py, hx, hy: trace(system, px, py, hx, hy).at(image))
        return np.stack(columns, axis=1).ravel()

    def jacobian(self, theta):
        image = self.system.items[-1].index
        columns = self._columns(lambda px, py, hx, hy: trace_ad(self.system, px, py, self.variables, theta, hx, hy, surfaces=[image]).at(image))
        values = np.stack([np.ravel(c.v) for c in columns], axis=1)
        tangents = np.stack([c.d for c in columns], axis=2)
        return values.ravel(), np.moveaxis(tangents, 0, 2).reshape(values.size, len(self.variables))


    def system_with(self, theta) -> OpticalSystem:
        from .adtrace import system_with_variables

        return system_with_variables(self.system, self.variables, theta)
