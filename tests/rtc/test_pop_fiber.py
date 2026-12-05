"""从 OpticStudio 的终面复场重算 POP 接收效率和 FICP 的七列。"""

import json
import math
import struct
from pathlib import Path

import numpy as np
import pytest

from rtc.registry import OPERANDS
from rtc.analysis.pop_fiber import PopField, gaussian_receiver, pop_fiber_overlap, read_zbf

TRUTH = Path(__file__).parents[1] / "fixtures" / "rtc" / "beams2" / "pop"


@pytest.mark.parametrize("name", ["narrow", "wide", "polarized"])
def test_ficp_from_exported_pop_field(name):
    data = json.loads((TRUTH / f"{name}.json").read_text(encoding="utf8"))
    grids = data["fields"]

    def component(prefix):
        return np.sqrt(grids[prefix + "Irradiance"]) * np.exp(1j * np.asarray(grids[prefix + "Phase"]))

    polarized = "EXPhase" in grids
    x_min, y_min, dx, dy = data["grid"]
    w0x, w0y = data["source_waists"]
    input_power = math.pi / 2 * data["peak_irradiance"] * w0x * w0y
    field = PopField(component("EX" if polarized else ""), dx, dy, x_min, y_min, data["wavelength_mm"], input_power,
                     ey=component("EY") if polarized else None, reference_radii=(data["POPD"][5], data["POPD"][8]))
    result = pop_fiber_overlap(field, gaussian_receiver(field, *data["receiver_waists"]))
    assert [result.coupling, result.system_efficiency, result.receiver_efficiency] == pytest.approx(
        data["POPD"][:3], rel=1e-9, abs=0.)
    assert [result.operand(i) for i in range(7)] == pytest.approx(data["FICP"], rel=1e-9, abs=0.)

    class SavedFields:
        def pop_fiber_inputs(self, surface, wave, selected_field):
            if (surface, wave, selected_field) != (0, 2, 1):
                raise ValueError("the saved field is at the configured image, wave 2, field 1")
            return field, gaussian_receiver(field, *data["receiver_waists"])

    values = [OPERANDS.evaluate("FICP", SavedFields(), 0, 2, [i, 1]) for i in range(7)]
    assert values == pytest.approx(data["FICP"], rel=1e-9, abs=0.)
    for column, expected in data.get("data_inputs", ()):
        assert OPERANDS.evaluate("FICP", SavedFields(), 0, 2, [column, 1]) == pytest.approx(expected, rel=1e-9, abs=0.)


def test_plane_referenced_field_and_extinguished_beam():
    field = PopField(np.ones((2, 3)), .5, 1., -.5, 0., .00055, 3.)
    result = pop_fiber_overlap(field, np.full((2, 3), 1j))
    assert result.coupling == pytest.approx(1.)
    assert result.ex == pytest.approx(1j)
    dark = PopField(np.zeros((2, 3)), .5, 1., -.5, 0., .00055, 3.)
    assert pop_fiber_overlap(dark, gaussian_receiver(dark, 1., 1.)).coupling == 0.


@pytest.mark.parametrize("name", ["polarized", "separate_xy"])
def test_zbf_uses_reported_complex_components_and_phase_reference(name):
    data = json.loads((TRUTH / f"{name}.json").read_text(encoding="utf8"))
    source_power = data.get("input_power", math.pi * math.prod(data["source_waists"]) * data["peak_irradiance"] / 2)
    field = read_zbf(TRUTH / f"{name}.zbf", input_power=source_power)
    assert [field.x_min, field.y_min, field.dx, field.dy] == pytest.approx(data["grid"])
    assert field.reference_radii == pytest.approx((data["POPD"][5], data["POPD"][8] if name == "polarized" else math.inf))
    assert (field.ey is not None) == (name == "polarized")
    components = ((field.ex, "EX"), (field.ey, "EY")) if field.ey is not None else ((field.ex, ""),)
    for actual, label in components:
        expected = np.sqrt(data["fields"][label + "Irradiance"]) * np.exp(1j * np.array(data["fields"][label + "Phase"]))
        np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-14)
    result = pop_fiber_overlap(field, gaussian_receiver(field, *data["receiver_waists"]))
    assert [result.operand(i) for i in range(7)] == pytest.approx(data["FICP"], rel=1e-9, abs=0.)

    class SavedFields:
        def pop_fiber_inputs(self, surface, wave, selected_field):
            if (surface, wave, selected_field) != (0, 2, 1):
                raise ValueError("the saved field is at the configured image, wave 2, field 1")
            return field, gaussian_receiver(field, *data["receiver_waists"])

    values = [OPERANDS.evaluate("FICP", SavedFields(), 0, 2, [i, 1]) for i in range(7)]
    assert values == pytest.approx(data["FICP"], rel=1e-9, abs=0.)


@pytest.mark.parametrize("change", ["header", "width", "polarization", "short", "long"])
def test_zbf_rejects_inconsistent_grid_before_loading_field(tmp_path, change):
    data = bytearray((TRUTH / "polarized.zbf").read_bytes())
    if change == "width":
        struct.pack_into("<i", data, 4, 33)
    elif change == "polarization":
        struct.pack_into("<i", data, 12, 3)
    else:
        data = {"header": data[:16], "short": data[:-1], "long": data + b"\0"}[change]
    path = tmp_path / "invalid.zbf"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        read_zbf(path, input_power=1.)


@pytest.mark.parametrize("units,mm", [(1, 10.), (2, 25.4), (3, 1000.)])
def test_zbf_length_units_preserve_physical_irradiance_and_phase(tmp_path, units, mm):
    source = TRUTH / "separate_xy.zbf"
    native = read_zbf(source, input_power=1.)
    data = bytearray(source.read_bytes())
    struct.pack_into("<i", data, 16, units)
    lengths = struct.unpack_from("<9d", data, 36)
    struct.pack_into("<9d", data, 36, *(length / mm for length in lengths))
    path = tmp_path / "converted.zbf"
    path.write_bytes(data)
    converted = read_zbf(path, input_power=1.)
    assert [converted.dx, converted.dy, converted.wavelength_mm, *converted.reference_radii] == pytest.approx(
        [native.dx, native.dy, native.wavelength_mm, *native.reference_radii])
    np.testing.assert_allclose(converted.ex, native.ex, rtol=1e-14)
