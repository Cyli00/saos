"""中心加权横向误差函数的数值交叉核对。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc.material import catalog_dir
from saos.backend.rtc import RtcBackend

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT 玻璃库")
@pytest.mark.parametrize("wave_weights,field_weights", [([1, 1, 1], [1, 1, 1]), ([3, 2, 1], [1, 2, 3]), ([0, 0, 1], [0, 1, 0])])
def test_center_weighted_spot_compared_to_codev_ray_intercepts(wave_weights, field_weights):
    ref = json.loads((FIXTURES / "rtc/optim/codev_sampling.json").read_text(encoding="utf-8"))
    backend = RtcBackend(None, standalone=True)
    backend.load(FIXTURES / "cases/sequential.zmx")
    lens = backend.lens
    lens.wavelengths[:3] = [(w, weight) for (w, _), weight in zip(lens.active_wavelengths, wave_weights)]
    lens.fields = [(x, y, weight) for (x, y, _), weight in zip(lens.fields, field_weights)]
    backend.merit_clear()
    backend.merit_add([{"type": "BLNK", "weight": 0}])
    backend.merit_wizard({"criterion": "center_weighted_spot", "start_at": 2})
    radius2 = np.sum(ref["transverse_um2"], axis=2)
    field_means = np.average(radius2, axis=1, weights=np.square(wave_weights))
    assert 2e6 * backend.merit_value() ** 2 == pytest.approx(np.average(field_means, weights=np.square(field_weights)), rel=1e-8)
