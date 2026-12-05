"""用原生梯度介质的三波长逐面近轴操作数、焦距及双主光线光瞳回放。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import firstorder, zmx
from rtc.analysis.cardinal import paraxial_ray
from rtc.material import GlassCatalog
from rtc.operands import Operands
from rtc.system import OpticalSystem

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "grin"


@pytest.mark.parametrize("file", sorted(DATA.glob("*.json")), ids=lambda file: file.stem)
def test_grin_paraxial_native_trace(file):
    record = json.loads(file.read_bytes())
    lens = zmx.parse_text(record["zmx"])
    catalog = GlassCatalog(DATA / "catalog")
    expected = record["first_order"]
    for wave, (um, _) in enumerate(lens.active_wavelengths, 1):
        system = OpticalSystem(lens, um, glasses=catalog)
        assert firstorder.effl(system) == pytest.approx(expected["EFFL"][wave-1], rel=1e-9)
        for surface, w, hx, hy, px, py, *row in record["paraxial"]:
            if w == wave:
                actual = paraxial_ray(system, surface, hx, hy, px, py)
                np.testing.assert_allclose([actual[k] for k in ("PARX", "PARY", "PATX", "PATY")],
                                           row, rtol=0., atol=1e-9)
        if wave == lens.primary_wave:
            assert firstorder.entrance_pupil_position(system) == pytest.approx(expected["ENPP"], abs=1e-9)
            assert firstorder.entrance_pupil_diameter(system) == pytest.approx(expected["EPDI"], rel=1e-9)
            pupil = Operands(system)
            assert pupil.expp() == pytest.approx(expected["EXPP"], rel=1e-9)
            assert pupil.expd() == pytest.approx(expected["EXPD"], rel=1e-9)
