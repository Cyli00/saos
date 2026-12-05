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


@pytest.mark.parametrize("operation", ["reverse", "scale", "make_focal"])
def test_q_surface_round_trip_through_editor(operation, tmp_path):
    from rtc import firstorder, geometry

    record = json.loads((FIXTURES.parent / "surfaces" / "QED_TYPE_con_high.json").read_text(encoding="utf-8"))
    source = zmx.parse_text(record["zmx"])
    q = source.surface(1)
    q.params.update({14: 49., 15: 9., 64: 1e-5})
    q.variable_params.add(64)
    system = OpticalSystem(source)
    factor = 1.25
    if operation == "reverse":
        result = tools.reverse_elements(source, 1, 3)
    elif operation == "scale":
        result = tools.scale_lens(source, factor)
    else:
        result = tools.make_focal(source, firstorder.effl(system) * factor)

    path = tmp_path / "transformed.zmx"
    native = rtc_lens.dump(result, carried=rtc_lens.carried_lines(record["zmx"]))
    path.write_text(native, encoding="utf-16")
    restored = zmx.parse(path)
    surface = restored.surface(3 if operation == "reverse" else 1)
    columns = [int(p[1]) for line in native.splitlines() if (p := line.split()) and p[0] == "XDAT"]
    assert len(columns) == len(set(columns))
    assert surface.variable_params == {64}
    assert surface.params.keys() == q.params.keys()
    xy_factor = 1. if operation == "reverse" else factor
    z_factor = -1. if operation == "reverse" else factor
    for n, value in q.params.items():
        expected = value * (z_factor if n >= 16 else xy_factor if n == 15 else 1.)
        assert surface.params[n] == pytest.approx(expected, rel=1e-12)
    before = geometry.make(q).sag(2., 3.)[0]
    after = geometry.make(surface).sag(xy_factor * 2., xy_factor * 3.)[0]
    assert after == pytest.approx(z_factor * before, rel=1e-12)
    reference = OpticalSystem(result) if operation == "reverse" else system
    for lens, scale in ((result, xy_factor), (restored, xy_factor)):
        rays = trace(OpticalSystem(lens), [.15, -.42], [.2, .63], 0., .3)
        baseline = trace(reference, [.15, -.42], [.2, .63], 0., .3)
        np.testing.assert_array_equal(rays.error, [0, 0])
        for column in ("x", "y", "z"):
            np.testing.assert_allclose(getattr(rays, column), scale * getattr(baseline, column), rtol=1e-12, atol=1e-10)
    if operation == "make_focal":
        assert firstorder.effl(OpticalSystem(restored)) == pytest.approx(firstorder.effl(system) * factor, rel=1e-12)


def test_aperture_tool_preserves_imported_grid_and_refuses_dimensional_edits():
    data = json.loads((FIXTURES / "tools_sequential.json").read_text(encoding="utf-8"))
    original = data["zmx_before"]
    start = original.index("  TYPE STANDARD", original.index("SURF 1\n") if "SURF 1\n" in original else original.index("SURF 1\r"))
    end = original.index("SURF 2", start)
    block = original[start:end].replace("  TYPE STANDARD", "  TYPE GRID_SAG", 1)
    records = ["FIMP surface map.dat", "GDAT 2 2 1 1 0 0 0 0 0", *[f"GARR {i} {i/10} 0 0 0 0" for i in range(4)]]
    block = block.replace("  FIMP", "\n".join("  " + line for line in records), 1)
    lens = zmx.parse_text(original[:start] + block + original[end:])
    saved = rtc_lens.dump(tools.convert_semi_diameters(lens), carried=rtc_lens.carried_lines(original))
    assert [s.strip() for s in saved.splitlines() if s.strip() in records] == records
    for edit in (lambda: tools.scale_lens(lens, 1.25), lambda: tools.reverse_elements(lens, 1, 3),
                 lambda: tools.make_focal(lens, 125.), lambda: tools.make_double_pass(lens, 3)):
        with pytest.raises(NotImplementedError, match="GRID_SAG"):
            edit()


def test_xdat_solve_fields_survive_save_and_block_unsupported_transform():
    record = json.loads((FIXTURES.parent / "surfaces" / "QED_TYPE_con_high.json").read_text(encoding="utf-8"))
    rows = record["zmx"].splitlines()
    index = next(i for i, line in enumerate(rows) if line.split()[:2] == ["XDAT", "4"])
    row = rows[index].split()
    row[3:] = ["2", "1", "-1", "0.125", "0", '""']
    rows[index] = "  " + " ".join(row)
    lens = zmx.parse_text("\n".join(rows))
    result = rtc_lens.dump(tools.convert_semi_diameters(lens))
    emitted = [line.split() for line in result.splitlines() if line.split()[:2] == ["XDAT", "4"]]
    assert len(emitted) == 1
    assert emitted[0][3:] == row[3:]
    with pytest.raises(NotImplementedError, match="XDAT"):
        tools.reverse_elements(lens, 1, 3)
    with pytest.raises(NotImplementedError, match="XDAT"):
        tools.scale_lens(lens, 2.)


@pytest.mark.parametrize("name", [
    "GRID_SAG", "GRID_PHA", "CUSPLINE", "XCUSPLIN", "QFREEFORM_mixed20", "POLYNOMI_angle",
    "PERIODIC", "ODDCOSIN", "BINARY_3", "BINARY_4", "ZONEPLAT", "CFRESNEL", "XFRESNEL",
    "GEN_FRES", "ABCDSURF", "RETROREF",
])
def test_surface_data_preserved_by_aperture_edit_and_dimensional_edits_refused(name, tmp_path):
    directory = FIXTURES.parent / "surfaces2"
    record = json.loads((directory / f"{name}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(record["zmx"])
    kind = lens.surface(1).type
    source = directory / record["dat"] if "dat" in record else None
    if source:
        external = tmp_path / source.name
        external.write_bytes(source.read_bytes())
        lens.import_surface_dat(1, external)
    snapshot = rtc_lens.dump(lens)
    for edit in (lambda: tools.reverse_elements(lens, 1, 3), lambda: tools.scale_lens(lens, 2.),
                 lambda: tools.make_focal(lens, 120.)):
        with pytest.raises(NotImplementedError, match=kind):
            edit()
    assert rtc_lens.dump(lens) == snapshot
    edited = tools.convert_semi_diameters(lens)
    path = tmp_path / "edited.zmx"
    rtc_lens.write(edited, path)
    if source:
        assert external.read_bytes() == source.read_bytes()
        external.unlink()
    restored = zmx.parse(path)
    before, after = lens.surface(1), restored.surface(1)
    assert after.type == kind and after.params == before.params
    assert after.raw.get("FIMP") == before.raw.get("FIMP")
    if before.grid is not None:
        np.testing.assert_array_equal(after.grid.nodes, before.grid.nodes)
    if source:
        exported = tmp_path / "exported.DAT"
        restored.export_surface_dat(1, exported)
        restored.import_surface_dat(1, exported)
        if before.grid is not None:
            np.testing.assert_array_equal(restored.surface(1).grid.nodes, before.grid.nodes)
        else:
            assert restored.surface(1).params == before.params


def test_grid_node_edit_replaces_native_records_once():
    record = json.loads((FIXTURES.parent / "surfaces2" / "GRID_SAG.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(record["zmx"])
    nodes = lens.surface(1).grid.nodes
    nodes[1, 2, 0] += .0125
    saved = rtc_lens.dump(tools.convert_semi_diameters(lens))
    assert saved.count("  GDAT ") == 1
    assert saved.count("  GARR ") == nodes.shape[0] * nodes.shape[1]
    np.testing.assert_array_equal(zmx.parse_text(saved).surface(1).grid.nodes, nodes)
