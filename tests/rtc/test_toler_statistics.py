import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from scipy.stats import ks_2samp

from rtc import zmx
from rtc.tolerance.criteria import Criterion
from rtc.tolerance.inverse import inverse_sensitivity
from rtc.tolerance.rows import Row
from rtc.tolerance.statistics import monte_carlo, statistics


FIXTURES = Path(__file__).parents[1] / "fixtures"
REPORTS = FIXTURES / "rtc" / "toler" / "reports"


def _record(name):
    return json.loads((REPORTS / f"{name}.json").read_text(encoding="utf-8"))


def _check_levels(summary, lines):
    expected = {int(line.split("%")[0]): float(line.split()[-1]) for line in lines}
    assert summary.percentiles == pytest.approx(expected, abs=5e-9)


@pytest.mark.parametrize("case,distribution", [
    ("sequential", "normal"), ("sequential", "uniform"), ("sequential", "parabolic"),
    ("iris", "normal"), ("folded", "normal"),
])
def test_monte_carlo_default_tolerances_against_independent_opticstudio_samples(case, distribution):
    recorded = _record(f"{case}_monte_carlo_{distribution}")
    mc = recorded["monte_carlo"]
    optical = np.asarray(mc["samples"], dtype=float)[:, 0]
    metadata = mc["columns"][0]
    summary = statistics(optical)
    assert summary.traceable == metadata["count"]
    assert summary.mean == pytest.approx(metadata["mean"], abs=1e-12)
    assert summary.population_sd == pytest.approx(metadata["population_sd"], abs=1e-12)
    assert summary.sample_sd == pytest.approx(metadata["sample_sd"], abs=1e-12)
    _check_levels(summary, [line for line in recorded["report"].splitlines() if "%" in line])

    lens = zmx.parse(FIXTURES / "cases" / f"{case}.zmx")
    rows = [Row.parse(r) for r in recorded["tolerances"]]
    result = monte_carlo(lens, len(optical), rows=rows, seed=1731, distribution=distribution)
    assert result.statistics.traceable == len(optical)
    error = np.sqrt((np.var(optical) + np.var(result.values)) / len(optical))
    assert abs(result.statistics.mean - summary.mean) < 4 * error
    assert ks_2samp(result.values, optical).pvalue > .001
    for level, threshold in result.statistics.percentiles.items():
        expected = level / 100
        rank_error = np.sqrt(2 * expected * (1 - expected) / len(optical))
        assert abs(np.mean(optical <= threshold) - expected) < 4 * rank_error


def test_native_yield_tables_and_trace_failures():
    examples = _record("sequential_criteria")["runs"]
    for name, example in examples.items():
        if name.startswith("yield_"):
            _check_levels(statistics(example["samples"]), example["levels"])
    boundaries = _record("yield_boundaries")
    for n, levels in boundaries["levels"].items():
        assert list(statistics(np.arange(int(n))).percentiles) == levels
    _check_levels(statistics(boundaries["mtf_samples"], higher_is_better=True), boundaries["mtf_levels"])
    runs = statistics([np.nan, .2, .1, np.nan])
    assert (runs.traceable, runs.best_trial, runs.worst_trial) == (2, 3, 2)
    assert statistics([np.nan, np.inf]) is None


def test_seed_resets_at_its_own_row_and_stat_changes_distribution():
    lens = zmx.parse_text(_record("single_operand_mc")["zmx"])
    first = Row("TRAD", 1, minimum=-.2, maximum=.2)
    second = replace(first, int1=2)
    seed = Row("SEED", 23)
    stat = Row("STAT", 2)
    kwargs = dict(criterion=Criterion(sampling=1), compensation="none", seed=17)
    original = monte_carlo(lens, 16, rows=[first], **kwargs)
    rows = [first, seed, stat, first, seed, second]
    result = monte_carlo(lens, 16, rows=rows, **kwargs)
    copy = monte_carlo(lens, 16, rows=rows, **kwargs)
    np.testing.assert_array_equal(result.deviations[:, 0], original.deviations[:, 0])
    np.testing.assert_array_equal(result.deviations[:, 1], result.deviations[:, 2])
    np.testing.assert_array_equal(result.values, copy.values)
    assert np.std(result.deviations[:, 1]) > np.std(original.deviations[:, 0])


def test_zernike_monte_carlo_coefficients_and_actual_spot_sizes():
    data = _record("zernike_draws")
    lens = zmx.parse_text(data["zmx"])
    result = monte_carlo(lens, 128, criterion=Criterion(sampling=1), compensation="none")
    optical = np.asarray(data["mc"]["samples"])
    fringe, standard = (result.coefficients[i] for i in result.row_indices)
    assert np.max(np.abs(fringe)) <= optical[0, 1]
    np.testing.assert_allclose(result.deviations, np.broadcast_to(optical[0, 1:], result.deviations.shape))
    np.testing.assert_allclose(np.linalg.norm(standard, axis=1), optical[0, 2])
    assert ks_2samp(standard.ravel(), np.ravel(data["coefficients"]["TEZI"])).pvalue > .001
    assert ks_2samp(result.values, optical[:, 0]).pvalue > .001
    for i, raw in enumerate(data["sample_lenses"]):
        actual = Criterion(sampling=1)(zmx.parse_text(raw))
        assert actual == pytest.approx(optical[i, 0], rel=1e-8)


@pytest.mark.parametrize("case", ["sequential", "iris", "folded"])
@pytest.mark.parametrize("mode", ["increment", "limit"])
def test_both_inverse_modes_against_native_adjusted_tolerance_table(case, mode):
    data = _record(f"{case}_inverse_{mode}")
    rows = [Row.parse(line) for line in data["tolerances"]]
    lens = zmx.parse(FIXTURES / "cases" / f"{case}.zmx")
    nominal = data["sensitivity"]["criteria"][0]["nominal"]
    target = .0002 if mode == "increment" else nominal + .0002
    inverse = inverse_sensitivity(lens, target, rows=rows, mode=mode)
    names = {r["operand"] for r in data["sensitivity"]["rows"]}
    endpoints = []
    for line in data["report"].splitlines():
        fields = [f.strip() for f in line.split("\t")]
        if len(fields) == 9 and fields[0] in names:
            endpoints.append(fields)
    for result, fields in zip(inverse.report.rows, endpoints, strict=True):
        assert result.operand.op == fields[0]
        for end, start in ((result.minimum, 3), (result.maximum, 6)):
            assert end.tolerance == pytest.approx(float(fields[start]), abs=2.5e-5)
            assert end.value == pytest.approx(float(fields[start + 1]), abs=6e-8)
            assert end.change <= .0002 + 1e-11
    untouched = set(range(len(rows))) - {r.index for r in inverse.report.rows}
    assert all(inverse.rows[i] == rows[i] for i in untouched)


def test_do_not_adjust_flag_preserves_limits_and_reports_actual_degradation():
    lens = zmx.parse(FIXTURES / "cases" / "iris.zmx")
    row = Row("TRAD", 1, minimum=-.2, maximum=.2, options="1 0 0 0")
    result = inverse_sensitivity(lens, .0002, rows=[row])
    assert result.rows == (row,)
    assert result.report.rows[0].minimum.change > .0002
