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
