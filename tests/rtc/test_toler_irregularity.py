import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.system import OpticalSystem
from rtc.tolerance.perturb import perturb, perturb_many
from rtc.tolerance.rows import Row
from rtc.trace import trace


TRUTH = Path(__file__).parents[1] / "fixtures" / "rtc" / "toler" / "perturb" / "irregularity_surfaces.json"


@pytest.mark.parametrize("case", ["TOROIDAL", "FZERNSAG", "FZERNSAG_short", "SZERNSAG", "BICONICZ", "IRREGULA"])
def test_irregularity_on_catalogued_surface_types(case):
    data = json.loads(TRUTH.read_text())["cases"][case]
    source = zmx.parse_text(data["nominal"])
    wave = next(r.minimum for r in source.tolerances if r.op == "TWAV")
    for rec in data["operands"].values():
        row = Row(rec["op"], 1, rec["int2"], -rec["maximum"], rec["maximum"], rec["int3"])
        for end, value in (("min", row.minimum), ("max", row.maximum)):
            saved = rec[end]
            expected = zmx.parse_text(saved["zmx"])
            surface = expected.surface(1)
            if len(expected.surfaces) != len(source.surfaces):
                assert surface.raw["HIDE"].split()[11] == "1"
                with pytest.raises(NotImplementedError, match="composite"):
                    perturb(source, row, value, wavelength=wave)
                continue
            trial = perturb(source, row, value, wavelength=wave)
            produced = trial.surface(1)
            assert produced.type == surface.type
            for k in produced.params.keys() | surface.params.keys():
                assert produced.params.get(k, 0.) == pytest.approx(surface.params.get(k, 0.), abs=1e-12, rel=1e-13)
            _image_rays(trial, saved)


def _image_rays(trial, saved):
    rays = np.asarray(saved["rays"])
    for w in set(rays[:, 0].astype(int)):
        t = rays[rays[:, 0] == w]
        system = OpticalSystem(trial, trial.active_wavelengths[w - 1][0])
        block = trace(system, t[:, 3], t[:, 4], t[:, 1], t[:, 2])
        np.testing.assert_array_equal(block.error, t[:, 5])
        np.testing.assert_array_equal(block.vig, t[:, 6])
        good = block.error == 0
        xyzlmn = np.column_stack([getattr(block, c)[good, -1] for c in "xyzlmn"])
        np.testing.assert_allclose(xyzlmn, t[good, 7:], atol=1e-9, rtol=0)


def test_monte_carlo_applies_surface_errors_to_the_nominal_irregular_surface():
    case = json.loads(TRUTH.read_text())["cases"]["IRREGULA"]
    source = zmx.parse_text(case["nominal"])
    wave = next(r.minimum for r in source.tolerances if r.op == "TWAV")
    for record in case["monte"]:
        saved = record["draws"][0]
        expected = zmx.parse_text(saved["zmx"]).surface(1)
        values = record["table"]["samples"][0][1:]
        changes = [(Row(op, 1), value, wave, expected.params[8] if op == "TIRR" else None)
                   for op, value in zip(record["order"], values, strict=True)]
        trial = perturb_many(source, changes, monte_carlo=True)
        assert trial.surface(1).params == pytest.approx(expected.params, abs=1e-12, rel=1e-12)
        _image_rays(trial, saved)


def test_irregular_surface_endpoints_match_the_saved_merit_function():
    from rtc.tolerance.criteria import Criterion

    source = zmx.parse_text(json.loads(TRUTH.read_text())["cases"]["IRREGULA"]["nominal"])
    measure = Criterion(sampling=2)
    runs = json.loads(TRUTH.with_name("irregular_sensitivity.json").read_text(encoding="utf-8"))["runs"]
    for run in runs:
        if not run["save"]:
            continue
        lo, hi = run["limits"]
        row = Row(run["op"], 1, 0, lo, hi)
        for end, value in (("MIN", lo), ("MAX", hi)):
            saved_merit = run["saved_merit"][end]
            actual = measure(perturb(source, row, value, wavelength=.543))
            assert actual == pytest.approx(saved_merit, rel=1e-9, abs=1e-12)
            if end == "MIN" and row.op != "TIRR":
                assert f"{row.op} requires surface 1 to be a Standard surface!" in run["report"]
                assert saved_merit == pytest.approx(measure(source), rel=1e-9)


@pytest.mark.parametrize("case", ("GRID_SAG_zern", "GRID_PHA", "XCUSPLIN", "QFREEFORM_mixed20",
                                  "POLYNOMI_angle", "BINARY_3", "BINARY_4", "ZONEPLAT"))
def test_tolerances_preserve_sampled_and_high_order_surfaces(case, tmp_path):
    from saos.backend.rtc_lens import write

    native = TRUTH.parents[2] / "surfaces2" / f"{case}.json"
    lens = zmx.parse_text(json.loads(native.read_text(encoding="utf-8"))["zmx"])
    original = lens.surface(1)
    for row in (Row("TIRR", 1), Row("TEZI", 1, 5, int3=2)):
        with pytest.raises(NotImplementedError, match=f"{row.op} on {original.type}"):
            perturb(lens, row, .01)

    trial = perturb(lens, Row("TTHI", 1, 1), .125)
    path = tmp_path / "perturbed.zmx"
    write(trial, path)
    saved = zmx.parse(path).surface(1)
    assert saved.type == original.type
    assert saved.thickness == pytest.approx(original.thickness + .125)
    assert {k: v for k, v in saved.params.items() if v} == {k: v for k, v in original.params.items() if v}
    if original.grid is not None:
        assert list(saved.grid.records()) == list(original.grid.records())
