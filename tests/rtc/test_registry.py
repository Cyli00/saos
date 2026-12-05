"""rtc.registry：登记、查表与按 OpticStudio 参数约定求值。"""

from __future__ import annotations

from pathlib import Path

import pytest

from rtc import zmx
from rtc.registry import Registry

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"


class LensOnly:
    def __init__(self, lens):
        self.lens = lens
        self.asked = []

    def lens_view(self):
        return self.lens

    def system(self, wave):
        self.asked.append(wave)
        return f"system {wave}"


def test_a_name_can_be_registered_once():
    registry = Registry()
    registry.register("abcd", summary="test")(lambda request: 1.0)
    with pytest.raises(ValueError, match="ABCD"):
        registry.register("ABCD", summary="again")(lambda request: 2.0)


def test_evaluate_passes_integers_and_six_data_values():
    registry = Registry()
    seen = []
    registry.register("ECHO", summary="echo")(lambda request: seen.append((request.int1, request.int2, request.data)) or 3.5)
    source = LensOnly(zmx.parse(CASES / "sequential.zmx"))
    assert registry.evaluate("echo", source, 2.0, 1, [0.5, -1]) == 3.5
    assert seen == [(2, 1, (0.5, -1.0, 0.0, 0.0, 0.0, 0.0))]
    with pytest.raises(KeyError, match="NOPE"):
        registry.evaluate("NOPE", source, 0, 0, [])


def test_wavelength_zero_is_the_primary_and_out_of_range_is_refused():
    registry = Registry()
    registry.register("WAVE", summary="system of Int2")(lambda request: float(request.system(request.int2).split()[-1]))
    lens = zmx.parse(CASES / "sequential.zmx")
    source = LensOnly(lens)
    assert registry.evaluate("WAVE", source, 0, 0, []) == lens.primary_wave
    assert registry.evaluate("WAVE", source, 0, 3, []) == 3
    with pytest.raises(ValueError, match="out of range"):
        registry.evaluate("WAVE", source, 0, len(lens.active_wavelengths) + 1, [])

