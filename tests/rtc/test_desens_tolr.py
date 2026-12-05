import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_merit import Evaluator, Row


FIX = Path(__file__).resolve().parents[1] / "fixtures/rtc/desens"


@pytest.mark.parametrize("case", ["sequential", "iris"])
@pytest.mark.parametrize("variant", ["nominal", "stress"])
def test_wizard_tolerance_merit_replays_native_settings(case, variant, monkeypatch):
    monkeypatch.setenv("RTC_ZEMAX_CONFIGS", str(FIX))
    ref = json.loads((FIX / f"{case}.json").read_text())["variants"][variant]
    backend = RtcBackend.from_lens(zmx.parse(FIX / f"{case}_{variant}.zmx"), recompute=False)
    settings = list(ref["tolr"].values())
    expected = [n for data in [*settings, *ref["mixed_files"]] for n in data["values"]]
    rows = [Row("TOLR", [*args, 0, 0, 0, 0, 0], weight=1.)
            for data in [*settings, *ref["mixed_files"]] for args in data["params"]]
    actual = Evaluator(backend, rows).evaluate()
    assert not actual.failed
    np.testing.assert_array_less(np.abs(np.array(actual.values) - expected),
                                 np.maximum(1e-6, 1e-6 * np.abs(expected)))


def test_configuration_overrides_combination_and_signed_mtf(monkeypatch):
    monkeypatch.setenv("RTC_ZEMAX_CONFIGS", str(FIX))
    ref = json.loads((FIX / "configurations.json").read_text())
    backend = RtcBackend.from_lens(zmx.parse(FIX / "sequential_configurations.zmx"), recompute=False)
    for last in (None, 1, 2):
        calls = [c for c in ref["calls"] if c["preceding_CONF"] == last]
        if last is None:
            calls.append(ref["geometric_mtf"])
        rows = [] if last is None else [Row("CONF", [last] + [0] * 7)]
        for call in calls:
            rows.extend(Row("TOLR", [*params, 0, 0, 0, 0, 0], weight=1) for params in call["params"])
        backend.select_configuration(2)
        actual = Evaluator(backend, rows).evaluate()
        assert not actual.failed
        assert backend.config == 2
        expected = [v for c in calls for v in c["values"]]
        np.testing.assert_allclose(actual.values[int(last is not None):], expected, rtol=0, atol=1e-6)
    values = [backend.operand("TOLR", k, 771, [1]) for k in range(3)]
    assert values == ref["merit_criterion"]["direct_values"]


def test_tolr_reports_missing_or_unknown_native_settings(tmp_path, monkeypatch):
    from rtc.tolerance.desens import tolerance_result

    monkeypatch.setenv("RTC_ZEMAX_CONFIGS", str(tmp_path))
    lens = zmx.parse(FIX / "sequential_nominal.zmx")
    with pytest.raises(NotImplementedError, match="saved tolerance settings"):
        tolerance_result(lens, 0, 0)
    (tmp_path / "TOP.CFG").write_bytes(b"truncated")
    with pytest.raises(NotImplementedError, match="unrecognized tolerance settings"):
        tolerance_result(lens, 0, 0)
