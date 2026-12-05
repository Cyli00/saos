"""有限采样 PSF 内的包围、方框及狭缝能量，像元内按恒定照度积分。"""

from __future__ import annotations

import numpy as np
from scipy.optimize import brentq


class ImageEnergy:
    """相对给定中心的像元能量积分。pitch 与半径单位相同，center 是从零起算的 (列, 行) 坐标。"""

    def __init__(self, intensity, pitch, center):
        values = np.array(intensity, dtype=float, copy=True)
        center = np.asarray(center, dtype=float)
        if values.ndim != 2 or not values.size or not np.isfinite(values).all() or values.min() < 0:
            raise ValueError("a nonempty finite nonnegative intensity grid is required")
        if center.shape != (2,) or not np.isfinite(center).all() or not np.isfinite(pitch) or pitch <= 0:
            raise ValueError("a finite center and positive pixel spacing are required")
        total = values.sum()
        if not np.isfinite(total) or total <= 0:
            raise ValueError("image energy must be finite and positive")
        self.weights = values/total
        self.pitch = pitch
        self.x = (np.arange(values.shape[1]+1)-.5-center[0])*pitch
        self.y = (np.arange(values.shape[0]+1)-.5-center[1])*pitch

    def fraction(self, radius, kind="encircled"):
        """给定半径或半宽所包围的能量占整张图的比例。"""
        if not np.isfinite(radius) or radius < 0 or kind not in ("encircled", "ensquared", "x", "y"):
            raise ValueError("invalid integration radius or aperture type")
        if radius == 0:
            return 0.
        extent_x, extent_y = abs(self.x).max(), abs(self.y).max()
        extent = {"encircled": np.hypot(extent_x, extent_y), "ensquared": max(extent_x, extent_y), "x": extent_x, "y": extent_y}
        if radius >= extent[kind]:
            return 1.
        if kind == "encircled":
            a = np.minimum(abs(self.x)/radius, 1.)
            b = np.minimum(abs(self.y[:, None])/radius, 1.)
            split = np.minimum(a, np.sqrt(1.-b*b))

            def primitive(t):
                return (t*np.sqrt(1.-t*t)+np.arcsin(t))/2

            area = (split*b+primitive(a)-primitive(split))*np.sign(self.x)*np.sign(self.y[:, None])
            coverage = np.diff(np.diff(area, axis=0), axis=1)*(radius/self.pitch)**2
        else:
            width = np.diff(np.clip(self.x, -radius, radius))/self.pitch
            height = np.diff(np.clip(self.y, -radius, radius))/self.pitch
            if kind == "x":
                coverage = width
            elif kind == "y":
                coverage = height[:, None]
            else:
                coverage = np.outer(height, width)
        return float(np.clip(np.sum(self.weights*np.clip(coverage, 0., 1.)), 0., 1.))

    def distance(self, fraction, kind="encircled"):
        """按能量比例反求半径或半宽。"""
        if not np.isfinite(fraction) or not 0 < fraction < 1:
            raise ValueError("energy fraction must be strictly between zero and one")
        bound = np.hypot(abs(self.x).max(), abs(self.y).max())
        return brentq(lambda r: self.fraction(r, kind)-fraction, 0., bound)
