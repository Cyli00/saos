from __future__ import annotations

import numpy as np

from .registry import register
from .system import OpticalSystem


def _global_operand(name):
    def compute(request):
        rotation, offset = request.system().global_matrix(request.int1)
        if name == "GLCR":
            if not 1 <= request.int2 <= 9:
                raise ValueError("GLCR matrix element must be between 1 and 9")
            return rotation.flat[request.int2 - 1]
        if name[-1] in "XYZ":
            return offset["XYZ".index(name[-1])]
        return rotation["ABC".index(name[-1]), 2]
    return compute


for _name in ("GLCA", "GLCB", "GLCC", "GLCR", "GLCX", "GLCY", "GLCZ"):
    register(_name, summary="Surface pose relative to the global coordinate reference surface", reconciled=True)(_global_operand(_name))


class Operands:

    def __init__(self, system: OpticalSystem):
        self.system = system
        self._blocks = {}

    def block(self, px, py):
        from .trace import trace

        key = (tuple(np.atleast_1d(px).ravel()), tuple(np.atleast_1d(py).ravel()))
        if key not in self._blocks:
            self._blocks[key] = trace(self.system, px, py)
        return self._blocks[key]

    def reax(self, surf: int, px=0.0, py=0.0):
        b = self.block(px, py)
        return b.at(surf)["x"]

    def reay(self, surf: int, px=0.0, py=0.0):
        b = self.block(px, py)
        return b.at(surf)["y"]

    def reac(self, surf: int, px=0.0, py=0.0):
        b = self.block(px, py)
        return b.at(surf)["n"]

    def raid(self, surf: int, px=0.0, py=0.0):
        b = self.block(px, py)
        k = b.surface_index.index(surf)
        it = self.system.items[k]
        zb = b.z[:, k]
        if k == 0:
            raise ValueError("第 1 面没有入射光线方向")
        l, m, n = b.l[:, k - 1], b.m[:, k - 1], b.n[:, k - 1]
        if self.system.has_pose:
            l, m, n = it.relative_pose[:3, :3].T @ np.stack((l, m, n))
        _, zx, zy = it.shape.sag(b.x[:, k], b.y[:, k])
        Nx, Ny, Nz = -np.asarray(zx, float), -np.asarray(zy, float), np.ones_like(zb)
        nn = np.sqrt(Nx * Nx + Ny * Ny + Nz * Nz)
        cos = np.abs((l * Nx + m * Ny + n * Nz) / nn)
        return np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))

    def trac(self, surf: int, px=0.0, py=0.0):
        b = self.block(px, py)
        c = self.block(0.0, 0.0)
        return b.at(surf)["y"] - c.at(surf)["y"][0]

    def indx(self, surf: int):
        k = self.system.items.index(next(it for it in self.system.items if it.index == surf))
        return self.system.n_before(k)

    def ssag(self, x, y, mode: int = 0):
        it = self.system.items[0]
        z, _, _ = it.shape.sag(x, y)
        if mode == 1:
            from .geometry import Standard

            z0, _, _ = Standard(it.surface).sag(x, y)
            z = np.asarray(z) - np.asarray(z0)
        return z

    def expp(self) -> float:
        return self.system.exit_pupil()[0]

    def expd(self) -> float:
        z, mag = self.system.exit_pupil()
        if self.system.stop is None:
            return float("nan")
        return 2.0 * abs(mag) * self.system.stop_pupil_radius()

    def strh(self, n: int = 24, image_pixels: int = 48, reference: str = "planar",
             kind: str = "square") -> float:
        from .psf import strehl_huygens

        return strehl_huygens(self.system, n=n, image_pixels=image_pixels,
                              reference=reference, kind=kind)

    def rms_wavefront(self, n: int = 32, kind: str = "square") -> float:
        from .psf import rms_wavefront

        return rms_wavefront(self.system, n=n, kind=kind)

    def ctgt(self, s1: int, s2: int) -> float:
        total = 0.0
        for it in self.system.items:
            if s1 <= it.index < s2:
                total += it.thickness
        return total

    def etgt(self, s1: int, s2: int) -> float:
        r = min(
            next(it for it in self.system.items if it.index == s1).semi,
            next(it for it in self.system.items if it.index == s2).semi,
        )
        return self.ctgt(s1, s2) + float(self.ssag_at(s2, r)) - float(self.ssag_at(s1, r))

    def ssag_at(self, surf: int, r):
        it = next(it for it in self.system.items if it.index == surf)
        z, _, _ = it.shape.sag(np.asarray(r, float), np.zeros_like(np.asarray(r, float)))
        return z

    def _ring(self, surf: int, n: int = 64, frac: float = 1.0):
        it = next(it for it in self.system.items if it.index == surf)
        th = np.linspace(0.0, 2 * np.pi, n, endpoint=False)
        r = frac * it.semi
        return r * np.cos(th), r * np.sin(th)

    def _thickness_map(self, s1: int, s2: int, n: int = 64):
        r = min(
            next(it for it in self.system.items if it.index == s1).semi,
            next(it for it in self.system.items if it.index == s2).semi,
        )
        th = np.linspace(0.0, 2 * np.pi, n, endpoint=False)
        x, y = r * np.cos(th), r * np.sin(th)
        a = next(it for it in self.system.items if it.index == s1).shape.sag(x, y)[0]
        b = next(it for it in self.system.items if it.index == s2).shape.sag(x, y)[0]
        return self.ctgt(s1, s2) + np.asarray(b, float) - np.asarray(a, float)

    def mnet(self, s1: int, s2: int, samples: int = 64) -> float:
        return float(self._thickness_map(s1, s2, samples).min())

    def mnct(self, s1: int, s2: int) -> float:
        return self.ctgt(s1, s2)

    def mnca(self, s1: int, s2: int, samples: int = 64) -> float:
        return float(self._thickness_map(s1, s2, samples).min())
