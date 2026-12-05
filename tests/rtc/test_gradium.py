"""Gradium 轴向折射率与真机 I1VA 的独立波长、材料和偏移采样对账。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import grin, zmx
from rtc.material import Catalog


DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "grin"


@pytest.mark.parametrize("glass", ["G14SFP", "G14SFN"])
def test_gradium_axial_index_through_catalog(glass):
    record = json.loads((DATA / "gradium-0.17.json").read_text(encoding="utf8"))
    probe = json.loads((DATA / "probes" / "gradium-axial-indices.json").read_text(encoding="utf8"))
    lens = zmx.parse_text(record["zmx"])
    wavelengths = [w for w, _ in lens.active_wavelengths] + [.58756]
    surface = lens.surface(1)
    surface.material = Catalog(glass)
    surface.params.update(dict.fromkeys((4, 5, 6, 7), 0.))
    for fraction, *expected in probe[glass]:
        surface.params[2] = fraction*5.8
        actual = [grin.index_gradient(grin.profile(surface, wave, DATA / "catalog"), 0., 0., 0.)[0]
                  for wave in wavelengths]
        np.testing.assert_allclose(actual, expected, atol=1.e-12, rtol=0.)
