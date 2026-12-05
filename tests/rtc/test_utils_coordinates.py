"""坐标转换的原生编辑器行与变换后的像面实光线。"""

from dataclasses import replace
import json
from pathlib import Path

import numpy as np
import pytest

from rtc import coordinates, tools, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend.rtc_lens import dump

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "utils"


def _equivalent(actual, expected):
    assert (actual.global_reference, len(actual.surfaces)) == (expected.global_reference, len(expected.surfaces))
    for a, b in zip(actual.surfaces, expected.surfaces, strict=True):
        assert (a.type, a.comment, a.raw, a.before, a.after, a.is_stop) == (
            b.type, b.comment, b.raw, b.before, b.after, b.is_stop)
        assert {k: replace(v, native="") for k, v in a.solves.items()} == {k: replace(v, native="") for k, v in b.solves.items()}
        np.testing.assert_allclose([a.thickness, a.curvature, a.semi_diameter, a.mech_semi_diameter],
                                   [b.thickness, b.curvature, b.semi_diameter, b.mech_semi_diameter], rtol=1e-12, atol=1e-13)
        np.testing.assert_allclose([a.params.get(i, 0) for i in range(1, 7)],
                                   [b.params.get(i, 0) for i in range(1, 7)], rtol=1e-12, atol=1e-13)


@pytest.mark.parametrize("base", ["sequential", "iris", "reflective", "mixed", "folded"])
def test_editor_coordinate_rows(base):
    data = json.loads((FIXTURES / f"tools_{base}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    for name in ("local_to_global", "global_to_local", "global_to_local_reverse"):
        row = data["experiments"][name]
        actual = getattr(coordinates, row["operation"])(lens, **row["params"])
        _equivalent(actual, zmx.parse_text(row["zmx_after"]))


def _image(lens, rows):
    rows = np.asarray(rows)
    for w in sorted(set(rows[:, 0])):
        selected = rows[rows[:, 0] == w]
        _, hx, hy, px, py = selected[:, :5].T
        result = trace(OpticalSystem(lens, lens.wavelengths[int(w) - 1][0]), px, py, hx, hy)
        np.testing.assert_array_equal(result.error, selected[:, 5])
        np.testing.assert_array_equal(result.vig, selected[:, 6])
        np.testing.assert_allclose(np.stack([getattr(result, k)[:, -1] for k in "xyzlmn"], axis=-1),
                                   selected[:, 7:], rtol=0, atol=1e-9)


def test_folded_global_editor_rows_roundtrip_and_rays():
    data = json.loads((FIXTURES / "variant_folded_convert.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    row = data["experiments"]["full_local_to_global"]
    expected = zmx.parse_text(row["zmx_after"])
    global_lens = coordinates.local_to_global(lens, **row["params"])
    _equivalent(global_lens, expected)
    reopened = zmx.parse_text(dump(global_lens))
    assert [s.raw.get("SCBD") for s in reopened.surfaces] == [s.raw.get("SCBD") for s in expected.surfaces]
    _image(global_lens, [r for r in row["rays"] if r[1:3] != [0, 0]])
    for order in ("Forward", "Reverse"):
        local = coordinates.global_to_local(reopened, 1, len(reopened.surfaces) - 2, order)
        assert len(local.surfaces) == len(lens.surfaces)
        assert local.global_reference == lens.global_reference
        _image(local, row["rays"])
    _equivalent(lens, zmx.parse_text(data["zmx_before"]))


def test_coordinate_return_tracks_moved_reference():
    data = json.loads((FIXTURES / "variant_folded_convert.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["experiments"]["full_local_to_global"]["zmx_after"])
    lens.surface(1).thickness += .5
    coordinates.refresh_coordinate_returns(lens)
    assert lens.surface(2).thickness == pytest.approx(-10.5)
    assert lens.surface(6).thickness == pytest.approx(-10)


def test_both_local_orders_against_native_after_combining_breaks():
    data = json.loads((FIXTURES / "variant_folded_global_breaks.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    for row in data["experiments"].values():
        result = coordinates.global_to_local(lens, **row["params"])
        _equivalent(result, zmx.parse_text(row["zmx_after"]))
        _image(result, row["rays"])


@pytest.mark.parametrize(("filename", "keys"), [("variant_folded_convert", ["pivot"]),
                                                 ("variant_sequential_pivot", ["True", "False"])])
def test_tilt_about_pivot_changes_the_native_group(filename, keys):
    data = json.loads((FIXTURES / f"{filename}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    for key in keys:
        row = data["experiments"][key]
        p = row["params"]
        result = tools.tilt_decenter_elements(lens, p["FirstSurface"], p["LastSurface"], p["DecenterX"], p["DecenterY"],
                                              p["TiltX"], p["TiltY"], p["TiltZ"],
                                              pivot=(p["PivotX"], p["PivotY"], p["PivotZ"]),
                                              global_coordinates=p["GlobalCoordinates"])
        _equivalent(result, zmx.parse_text(row["zmx_after"]))
        if "rays" in row:
            _image(result, row["rays"])
