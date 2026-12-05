import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.system import OpticalSystem
from rtc.tolerance.criteria import Criterion
from rtc.tolerance.engine import evaluate, plan, sensitivity
from rtc.tolerance.perturb import perturb, perturb_many
from rtc.tolerance.rows import Row
from rtc.trace import trace
from saos.backend import rtc_lens


FIXTURES = Path(__file__).parents[1] / "fixtures"
TRUTH = FIXTURES / "rtc" / "toler"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _rays(lens, records, config=None):
    a = np.array(records)
    for wave in set(a[:, 0].astype(int)):
        t = a[a[:, 0] == wave]
        sys = OpticalSystem(lens, lens.active_wavelengths[wave-1][0], config=config)
        block = trace(sys, t[:, 3], t[:, 4], t[:, 1], t[:, 2])
        np.testing.assert_array_equal(block.error, t[:, 5])
        np.testing.assert_array_equal(block.vig, t[:, 6])
        good = t[:, 5] == 0
        for i, name in enumerate(("x", "y", "z", "l", "m", "n"), 7):
            np.testing.assert_allclose(getattr(block, name)[good, -1], t[good, i], atol=1e-9, rtol=0)


@pytest.mark.parametrize("path", [TRUTH/"perturb"/f"{case}.json" for case in
                          ("sequential", "iris", "folded", "reflective", "sequential_mce", "sequential_asphere")],
                         ids=lambda p: p.stem)
def test_tolerance_endpoints_match_saved_opticstudio_rays(path):
    data = _read(path)
    base = zmx.parse_text(data["zmx"])
    wavelength = next(r.minimum for r in base.tolerances if r.op == "TWAV")
    for rec in data["operands"].values():
        i, j, k = rec["params"]
        row = Row(rec["operand"], i, j, *rec["limits"], k)
        for side, value in zip(("min", "max"), rec["limits"]):
            if not rec.get(side):
                continue
            trial = perturb(base, row, value, wavelength=wavelength)
            _rays(trial, rec[side]["rays"])
            for config, samples in rec[side].get("configurations", {}).items():
                configured = perturb(base, row, value, wavelength=wavelength, config=int(config))
                _rays(configured, samples)


def test_nested_element_errors_use_the_original_surface_numbers():
    d = _read(TRUTH/"perturb"/"nested.json")
    lens = zmx.parse_text(d["nominal"])
    entries, _ = plan(lens)
    for data, values in zip(d["draws"], d["table"]["samples"], strict=True):
        changes = [(row, v, wave) for (_, row, wave, _), v in zip(entries, values[1:], strict=True)]
        _rays(perturb_many(lens, changes, monte_carlo=True), data["rays"])
    with pytest.raises(ValueError, match="outermost"):
        perturb_many(lens, changes[::-1])


def test_tolerance_table_round_trip_and_removal(tmp_path):
    f = _read(TRUTH/"wizard"/"flags.json")
    lens = zmx.parse(FIXTURES/"cases"/"sequential.zmx")
    rows = [replace(Row.parse(line), comment=original[7]) for line, original in zip(f["tol_lines"], f["rows"], strict=True)]
    lens.tolerances = rows
    file = tmp_path/"tolerances.zmx"
    rtc_lens.write(lens, file)
    read = zmx.parse(file)
    assert read.tolerances == rows
    assert [(r.ignored, r.inverse_fixed) for r in rows] == [(r[9], r[8]) for r in f["rows"]]
    assert all(r.op != "TCMM" for r in read.mfe)
    read.tolerances = []
    rtc_lens.write(read, file)
    assert not zmx.parse(file).tolerances


@pytest.mark.parametrize("case", ["sequential", "iris", "folded"])
@pytest.mark.parametrize("mode", ["paraxial", "none"])
def test_default_sensitivity_report(case, mode):
    d = _read(TRUTH/"reports"/f"{case}_sensitivity_{mode}.json")
    lens = zmx.parse(FIXTURES/"cases"/f"{case}.zmx")
    result = sensitivity(lens, list(map(Row.parse, d["tolerances"])), compensation=mode)
    native = d["sensitivity"]
    assert result.nominal == pytest.approx(native["criteria"][0]["nominal"], rel=1e-9)
    effects = []
    for actual, expected in zip(result.rows, native["rows"], strict=True):
        assert actual.operand.op == expected["operand"]
        target = expected["effect"][0]
        effects.extend(target)
        np.testing.assert_allclose([actual.minimum.change, actual.maximum.change], target, rtol=1e-6, atol=2e-13)
    if mode == "paraxial":
        comp = native["compensators"][0]
        stats, = result.compensator_statistics
        np.testing.assert_allclose([stats.minimum, stats.maximum, stats.mean, stats.population_sd],
                                   [comp["min"], comp["max"], comp["mean"], comp["sd"]], atol=2e-12)
    rss = np.sqrt(np.dot(effects, effects) / 2)
    assert result.rss == pytest.approx(rss, rel=1e-9)
    assert result.estimated == pytest.approx(result.nominal + rss, rel=1e-9)


@pytest.mark.parametrize("case", ["sequential", "iris", "folded"])
def test_native_sampling_and_criteria(case):
    d = _read(TRUTH/"reports"/f"{case}_criteria.json")
    lens = zmx.parse_text(d["zmx"])
    for name, kind in (("RMSSpotRadius", "spot"), ("RMSSpotX", "spot_x"), ("RMSSpotY", "spot_y"),
                       ("DiffMTFAverage", "mtf_average"), ("DiffMTFSag", "mtf_sagittal"), ("DiffMTFTan", "mtf_tangential"),
                       ("GeometricMTFAverage", "geometric_mtf_average"), ("GeometricMTFSag", "geometric_mtf_sagittal"),
                       ("GeometricMTFTan", "geometric_mtf_tangential"), ("RMSWavefront", "wavefront"), ("MeritFunction", "merit"), ("BoresightError", "boresight")):
        expected = d["runs"][name]["sensitivity"]["criteria"][0]["nominal"]
        result = sensitivity(lens, criterion=Criterion(kind), compensation="none")
        assert result.nominal == pytest.approx(expected, rel=1e-6, abs=1e-13)
        expected_changes = d["runs"][name]["sensitivity"]["rows"][0]["effect"][0]
        actual = result.rows[0]
        np.testing.assert_allclose([actual.minimum.change, actual.maximum.change], expected_changes,
                                   rtol=1e-6, atol=1e-12)


def test_compensator_optimization_improves_nominal_within_native_limits():
    lens = zmx.parse(FIXTURES/"cases"/"sequential.zmx")
    row = Row("COMP", 3, minimum=-.1, maximum=.1)
    value, (delta,), _ = evaluate(lens, compensation="optimize", controls=[row], cycles=5)
    assert value < Criterion()(lens)
    assert abs(delta) <= .1 + 1e-12


def test_percent_radius_uses_the_signed_nominal_radius():
    d = _read(TRUTH/"perturb"/"radius_percent.json")
    lens = zmx.parse_text(d["zmx"])
    row = next(r for r in lens.tolerances if r.op == "TRAD")
    for side, value in (("min", row.minimum), ("max", row.maximum)):
        result = perturb(lens, row, value)
        assert result.surface(row.int1).radius == pytest.approx(d[side]["radius"], rel=1e-14)
        _rays(result, d[side]["rays"])


def test_save_writes_native_endpoints_and_honors_ignore(tmp_path):
    lens = zmx.parse(FIXTURES/"cases"/"sequential.zmx")
    radius = lens.surface(1).radius
    rows = [Row("TRAD", 1, minimum=-.1, maximum=.2), Row("SAVE", 7),
            Row("TRAD", 2, minimum=-.1, maximum=.1), Row("SAVE", 8, options="0 0 0 1")]
    sensitivity(lens, rows, compensation="none", save=tmp_path)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["TSAV_MAX_0007.ZMX", "TSAV_MIN_0007.ZMX"]
    assert zmx.parse(tmp_path/"TSAV_MIN_0007.ZMX").surface(1).radius == pytest.approx(radius-.1)
    assert zmx.parse(tmp_path/"TSAV_MAX_0007.ZMX").surface(1).radius == pytest.approx(radius+.2)
    assert lens.surface(1).radius == radius
