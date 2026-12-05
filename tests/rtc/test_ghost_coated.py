"""镀膜鬼像的同孔径、同波长通量，用独立折返处方的 OpticStudio CODA 核对。"""

import json
from pathlib import Path

import numpy as np

from rtc import zmx
from rtc.analysis.ghost_energy import ghost_image
from rtc.coating import CoatingFile
from rtc.system import OpticalSystem


def test_coated_double_bounce_unpolarized_power():
    path = Path(__file__).parents[1] / "fixtures" / "rtc" / "beams2" / "ghost" / "sequential_split.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    catalog = CoatingFile.parse("IDEAL SPLIT 0.50 0.50")
    system = OpticalSystem(zmx.parse_text(data["zmx"]))
    result = ghost_image(system, *data["pair"], density=data["density"], catalog=catalog)
    np.testing.assert_allclose(result.ray_power, data["folded_CODA"], rtol=1e-9, atol=0.)
    np.testing.assert_allclose(result.nominal_power, np.mean(data["nominal_CODA"]), rtol=1e-9, atol=0.)
    irradiance = np.mean(data["folded_CODA"]) / np.mean(data["nominal_CODA"]) * (result.nominal_rms / result.ghost_rms)**2
    np.testing.assert_allclose(result.irradiance_ratio, irradiance, rtol=1e-9, atol=0.)
