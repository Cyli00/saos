import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.scan import LensSource
from rtc.tolerance.diffraction import diffraction_axes


FIXTURES = Path(__file__).parents[1] / "fixtures"
DATA = json.loads((FIXTURES / "rtc/toler/differential/sparse_mtf.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", DATA["cases"])
def test_sparse_and_fft_axes_against_native_operands(case):
    source = LensSource(zmx.parse(FIXTURES / "cases" / f"{case}.zmx"))
    for sampling, wave, field, frequency, sagittal, tangential in DATA["cases"][case]:
        axes = diffraction_axes(source, field, frequency, sampling, wave=wave)
        np.testing.assert_allclose(axes, [sagittal, tangential], rtol=0, atol=2e-9)


def test_circular_pupil_through_cutoff():
    ideal = DATA["ideal"]
    source = LensSource(zmx.parse_text(ideal["zmx"]))
    for sampling, frequency, expected in ideal["rows"]:
        if sampling > 3 and frequency not in (0., 30., ideal["cutoff"]):
            continue
        axes = diffraction_axes(source, 1, frequency, sampling, wave=1)
        np.testing.assert_allclose(axes, expected, rtol=0, atol=2e-12)
