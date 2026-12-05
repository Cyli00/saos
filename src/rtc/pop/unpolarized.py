"""按两个正交线偏振的独立传播结果，生成非相干的 POP 输出。"""

from dataclasses import dataclass, replace

import numpy as np

from .beam import BeamPlane


@dataclass(frozen=True)
class IncoherentPlane(BeamPlane):
    """states 是 +45° 和 +135° 入射的两个全功率复场。field 是原生终面输出，各分量为均方根振幅、相位为零。"""

    states: tuple[BeamPlane, BeamPlane]


def propagate_unpolarized(system, settings, *, end):
    """传播两组独立的 Jones 态，逐面返回等功率非相干混合及其构成态。"""
    from .engine import advance, propagate

    first_path = propagate(system, replace(settings, jones=(1., 1.)), end=end)
    start = first_path[0]
    # 真机在起始面出射后旋转第一态，形成第二态，然后独立向后传播。
    second = replace(start, field=replace(start.field, ex=-start.field.ey, ey=start.field.ex))
    planes = []
    for first in first_path:
        if first.surface != start.surface:
            second = advance(system, first.surface-1, second)
        a, b = first.field, second.field
        if (a.ex.shape != b.ex.shape or
                not np.allclose((a.dx, a.dy, a.x_min, a.y_min), (b.dx, b.dy, b.x_min, b.y_min),
                                rtol=1e-12, atol=0.)):
            raise NotImplementedError("unpolarized POP incident states need a common output grid")
        display = replace(a, ex=np.hypot(abs(a.ex), abs(b.ex))/np.sqrt(2.),
                          ey=np.hypot(abs(a.ey), abs(b.ey))/np.sqrt(2.))
        planes.append(IncoherentPlane(first.surface, display, first.pilot_x, first.pilot_y, first.index,
                                      (first, second)))
    return tuple(planes)
