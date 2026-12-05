"""在新面型处方上检查光束传递、折返追迹及可计算范围。"""

import json
import math
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.gaussian import paraxial_gaussian
from rtc.analysis.ghost import ghost_focus, ghost_path
from rtc.analysis.ghost_energy import ghost_image
from rtc.system import OpticalSystem
from rtc.trace import trace


def _record(name):
    path = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_anamorphic_beam_size_at_second_surface():
    system = OpticalSystem(zmx.parse_text(_record("PARAX_XY")["zmx"]))
    waist = .05
    space = system.items[0].thickness / system.items[0].n_after
    for axis, power in (("x", .011), ("y", .008)):
        size = math.hypot(waist * (1 - space * power), space * system.wavelength * .001 / (math.pi * waist))
        assert paraxial_gaussian(system, waist, axis=axis)[1].size == pytest.approx(size, rel=1e-12)


def test_extended_asphere_in_folded_lens_against_recorded_ray():
    record = _record("XASPHERE")
    lens = zmx.parse_text(record["zmx"])
    wave, hx, hy, px, py = record["rays"][1]
    system = OpticalSystem(lens, lens.wavelengths[wave - 1][0])
    path = ghost_path(system, 3, 1)
    block = trace(path.system, px, py, hx, hy)
    assert block.error[0] == 0
    observed = [getattr(block, key)[0, 0] for key in ("x", "y", "z", "l", "m", "n")]
    assert observed == pytest.approx(record["trace"]["1"][1][2:], rel=0, abs=1e-9)
    for k, original in enumerate(path.original):
        if original == 1:
            sag, _, _ = system.items[0].shape.sag(block.x[0, k], block.y[0, k])
            assert block.z[0, k] == pytest.approx(sag, rel=0, abs=1e-10)


@pytest.mark.parametrize("analysis", [paraxial_gaussian, ghost_focus])
def test_finite_height_surface_requires_special_paraxial_transfer(analysis):
    system = OpticalSystem(zmx.parse_text(_record("CONJUGAT")["zmx"]))
    with pytest.raises(NotImplementedError, match=r"surface 1 \(CONJUGAT\)"):
        analysis(system)


@pytest.mark.parametrize("name", ["DGRATING", "PARAX_XY"])
def test_ghost_energy_requires_snell_refraction_at_index_boundaries(name):
    system = OpticalSystem(zmx.parse_text(_record(name)["zmx"]))
    with pytest.raises(NotImplementedError, match=name):
        ghost_image(system, 3, 1)
