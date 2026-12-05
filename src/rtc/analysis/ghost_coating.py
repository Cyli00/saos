"""在折返光路中保留原介质基底和膜层次序，累计非偏振光的两个正交入射态。"""

from copy import copy
from dataclasses import replace

import numpy as np

from ..material import Air
from ..polarization import propagate


class _PathCoatings:
    def __init__(self, catalog, original, path):
        self.catalog = catalog
        self.interfaces = {}
        first, second = path.bounces
        before_air = True
        reverse_layers = {}
        for item in original.items:
            after_air = isinstance(item.medium, Air)
            reverse_layers[item.index] = after_air and not before_air
            if not item.reflect and item.type != "COORDBRK":
                before_air = after_air
        for visit, orig in enumerate(path.original, 1):
            item = original.items[orig - 1]
            returning = first < visit <= second
            n_front, n_back = abs(original.n_before(orig - 1)), abs(item.n_after)
            self.interfaces[str(visit)] = (item.surface.coating, n_front if returning else n_back,
                                            item.reflect, reverse_layers[orig] != returning)

    def coefficients(self, name, wavelength, primary, n_in, n_out, angle_deg, **options):
        coating, substrate, mirror, reverse = self.interfaces[name]
        return self.catalog.coefficients(coating, wavelength, primary, n_in, substrate, angle_deg,
                                         **dict(options, mirror=mirror, reverse=reverse))


def coated_power(original, path, block, start, catalog):
    """由实际入射角、双侧介质及往返膜序求每条光线的通量，含玻璃内部透过率。"""
    system = path.system
    if path.bounces:
        catalog = _PathCoatings(catalog, original, path)
        system = copy(system)
        system.items = [replace(it, surface=replace(it.surface, coating=str(it.index))) for it in system.items]
    traced = propagate(system, block, start, catalog=catalog)
    return np.where((block.error == 0) & (block.vig == 0), traced.intensity(unpolarized=True), 0.)
