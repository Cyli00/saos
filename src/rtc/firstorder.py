from __future__ import annotations

import numpy as np

from .system import OpticalSystem

PARABASAL = 1e-4
FNUM_CAP = 10000.0


def _image_index(system: OpticalSystem) -> float:
    return system.n_before(len(system.items) - 1)


def entrance_pupil_diameter(system: OpticalSystem) -> float:
    return 2.0 * float(system.pupil_radius())


def entrance_pupil_position(system: OpticalSystem) -> float:
    return float(system.entrance_pupil()[0])


def effl(system: OpticalSystem) -> float:
    from .trace import _trace_block

    from .grin import KINDS

    mixed = any(getattr(it.shape, "real_paraxial_step", False) or it.type in KINDS for it in system.items) and not system.has_pose
    if system.has_pose or mixed or any(getattr(it.shape, "analytic_paraxial", False) for it in system.items):
        if system.consider_breaks or mixed:
            aperture = system.lens.aperture_type
            if aperture == "EPD":
                h = system.lens.aperture_value * PARABASAL
            elif aperture in ("FLOA", "FNO"):
                h = 0.1
            else:
                raise NotImplementedError("Consider Coordinate Breaks: EFFL launch height for object NA")
            for attempt in range(10):
                _, _, ux, slope = system.paraxial_path((0, h), (0, 0), len(system.items) - 2, real_surfaces=mixed)[-1]
                if abs(slope) <= 0.2 * np.sqrt(1.0 + ux * ux + slope * slope) or attempt == 9:
                    break
                h *= 0.1
        else:
            h = 1.0
            slope = system._paraxial(h, 0.0)[-2][2]
        return -h * system.items[-2].sign / (slope * abs(_image_index(system))) if slope else float("inf")
    epd = entrance_pupil_diameter(system)
    h = PARABASAL * (epd if np.isfinite(epd) and epd > 0 else 1.0)
    start = (np.array([0.0]), np.array([h]), np.array([0.0]), np.array([[0.0, 0.0, 1.0]]))
    block = _trace_block(system, [0.0], [0.0], start=start)
    if block.error[0] != 0:
        raise ValueError(f"近轴附近光线在第 {abs(int(block.error[0]))} 面丢失，EFL 无定义")
    m, n = float(block.m[0, -2]), float(block.n[0, -2])
    if m == 0.0:
        return float("inf")
    sigma = float(system.items[-2].sign)
    return -h * abs(n) * sigma / m / abs(_image_index(system))


def isfn(system: OpticalSystem) -> float:
    return effl(system) / entrance_pupil_diameter(system)


def wfno(system: OpticalSystem) -> float:
    from .trace import trace

    block = trace(system, [0.0, 0.0, 0.0, 1.0, -1.0], [0.0, 1.0, -1.0, 0.0, 0.0])
    if np.any(block.error != 0):
        raise ValueError("边缘光线追不到像面，WFNO 的缩小光瞳外推未实现")
    d = np.stack([block.l[:, -2], block.m[:, -2], block.n[:, -2]], axis=1)
    sin = np.linalg.norm(np.cross(d[1:], d[0]), axis=1)
    na2 = float(np.mean((abs(_image_index(system)) * sin) ** 2))
    if na2 == 0.0:
        return FNUM_CAP
    return min(1.0 / (2.0 * np.sqrt(na2)), FNUM_CAP)


def totr(system: OpticalSystem) -> float:
    z = [it.vertex_z for it in system.items]
    return float(max(z) - min(z))


def tthi(lens, first: int, last: int, config: int = 1) -> float:
    lo, hi = sorted((int(first), int(last)))
    return float(sum(lens.thickness(i, config) for i in range(lo, hi + 1)))


def petzval_radius(system: OpticalSystem) -> float:
    if not any(x or y for x, y, _ in system.lens.fields):
        return 0.0
    total = 0.0
    for k, it in enumerate(system.items[:-1]):
        if it.type == "PARAXIAL":
            continue
        n1, n2 = system.n_before(k), it.n_after
        total += it.shape.petzval_curvature() * (n2 - n1) / (n1 * n2)
    if total == 0.0:
        return 0.0
    return -1.0 / (abs(system.items[-1].n_after) * total)
