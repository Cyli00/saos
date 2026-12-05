import copy
from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from rtc import tools, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend import rtc_lens


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "utils"
EDITORS = {
    "reverse": tools.reverse_elements, "scale": tools.scale_lens, "make_focal": tools.make_focal,
    "double_pass": tools.make_double_pass, "fold": tools.add_fold_mirror,
    "replace_vignetting": tools.replace_vignetting, "remove": tools.remove_all_apertures,
}


def _apply(lens, op, params):
    if op in ("circular", "maximum", "floating"):
        return tools.convert_semi_diameters(lens, op)
    if op == "tilt_decenter":
        args = [params[k] for k in ("FirstSurface", "LastSurface", "DecenterX", "DecenterY", "TiltX", "TiltY", "TiltZ")]
        pivot = tuple(params.get(k, 0.) for k in ("PivotX", "PivotY", "PivotZ"))
        return tools.tilt_decenter_elements(lens, *args, pivot=pivot if any(pivot) else None,
                                           global_coordinates=params.get("GlobalCoordinates", False))
    return EDITORS[op](lens, **params)


def _cases():
    for path in sorted(FIXTURES.glob("*.json")):
        if not path.name.startswith(("tools_", "variant_")):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for name, example in data["experiments"].items():
            op = example["operation"]
            if op in ("circular", "maximum", "floating", "tilt_decenter", *EDITORS):
                yield pytest.param(path, name, id=f"{path.stem}-{name}")


def _surface(s, t):
    discrete = ("index", "type", "glass", "mirror", "is_stop", "comment", "coating", "coating_layers", "coating_pickups",
                "semi_fixed", "mech_fixed", "semi_variable", "solve_radius", "solve_thickness", "variable_params",
                "aperture_code", "reverse_after", "model_nd", "model_vd", "model_dpgf")
    for key in discrete:
        assert getattr(s, key) == getattr(t, key), (s.index, key)
    for key in ("SSID", "SLAB", "HIDE", "MIRR", "FIMP", "POPS", "OEMA", "COST", "SCBD"):
        assert s.raw.get(key) == t.raw.get(key), (s.index, key)
    assert {k: replace(v, native="") for k, v in s.solves.items()} == {k: replace(v, native="") for k, v in t.solves.items()}
    numeric = ["curvature", "conic", "thickness", "ap_min", "ap_max", "ap_dx", "ap_dy"]
    numeric += ["semi_diameter", "mech_semi_diameter"]
    for key in numeric:
        assert getattr(s, key) == pytest.approx(getattr(t, key), rel=1e-12, abs=1e-12), (s.index, key)
    for record, expected in zip(s.component_records, t.component_records, strict=True):
        for value, ref in zip(record.split(), expected.split(), strict=True):
            try:
                number = float(ref)
            except ValueError:
                assert value == ref
            else:
                assert float(value) == pytest.approx(number, rel=1e-12, abs=1e-12)
    for key in ("before", "after"):
        a, b = getattr(s, key), getattr(t, key)
        if a is None or b is None:
            assert a == b
        else:
            assert a.order == b.order
            np.testing.assert_allclose(a.values(), b.values(), rtol=1e-12, atol=1e-12)
    for key in ("params", "extra"):
        a, b = getattr(s, key), getattr(t, key)
        assert a == pytest.approx(b, rel=1e-12, abs=1e-12)


def _rays(lens, rows):
    for wave in sorted({row[0] for row in rows}):
        a = np.array([row for row in rows if row[0] == wave], dtype=float)
        system = OpticalSystem(lens, lens.active_wavelengths[wave - 1][0])
        b = trace(system, a[:, 3], a[:, 4], a[:, 1], a[:, 2])
        np.testing.assert_array_equal(b.error, a[:, 5])
        ok = b.error == 0
        np.testing.assert_array_equal(b.vig[ok], a[ok, 6])
        coords = np.column_stack([getattr(b, key)[:, -1] for key in ("x", "y", "z", "l", "m", "n")])
        np.testing.assert_allclose(coords[ok], a[ok, 7:13], rtol=0., atol=1e-9)


@pytest.mark.parametrize("path,name", list(_cases()))
def test_editor_native_output(path, name):
    data = json.loads(path.read_text(encoding="utf-8"))
    before = zmx.parse_text(data["zmx_before"])
    original = copy.deepcopy(before)
    e = data["experiments"][name]
    if data["base"] == "mixed" and e["operation"] == "double_pass":
        with pytest.raises(NotImplementedError):
            _apply(before, e["operation"], e["params"])
        return
    actual = _apply(before, e["operation"], e["params"])
    assert before == original
    expected = zmx.parse_text(e["zmx_after"])
    assert actual.global_reference == expected.global_reference
    assert actual.aperture_value == pytest.approx(expected.aperture_value, rel=1e-12)
    assert actual.vignetting == expected.vignetting
    for a, b in zip(actual.mce, expected.mce, strict=True):
        assert (a.op, a.surface, a.config) == (b.op, b.surface, b.config)
        np.testing.assert_equal(a.solve, b.solve)
        assert a.value == pytest.approx(b.value, rel=1e-12, nan_ok=True)
    for a, b in zip(actual.surfaces, expected.surfaces, strict=True):
        _surface(a, b)
    if data["base"] != "mixed":
        view = tools._configuration(actual, actual.current_config) if actual.num_configs > 1 else actual
        _rays(view, e["rays"])


def test_rewritten_binary_extra_data_and_pickups_survive_serialization():
    data = json.loads((FIXTURES / "variant_sequential_binary_pickup.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    scaled = tools.scale_lens(lens, 1.25)
    text = rtc_lens.dump(scaled, carried=rtc_lens.carried_lines(data["zmx_before"]))
    reread = zmx.parse_text(text)
    expected = zmx.parse_text(data["experiments"]["scale"]["zmx_after"])
    for a, b in zip(reread.surfaces, expected.surfaces, strict=True):
        _surface(a, b)


def test_nonsequential_editor_is_unavailable():
    data = json.loads((FIXTURES / "tools_non_sequential.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    with pytest.raises(NotImplementedError, match="sequential"):
        tools.convert_semi_diameters(lens)
