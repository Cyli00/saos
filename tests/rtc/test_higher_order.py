"""Buchdahl–Rimmer 五阶像差与七阶球差的 CODE V 2026 离线对照。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.aberrations import higher_order_aberrations
from rtc.system import OpticalSystem

FIXTURES = Path(__file__).parents[1] / "fixtures"


@pytest.mark.parametrize("name", ["sequential", "reflective"])
def test_cross_checked_surface_contributions(name):
    reference = json.loads((FIXTURES / "rtc" / "utils" / f"codev_{name}.json").read_text(encoding="utf-8"))
    system = OpticalSystem(zmx.parse(FIXTURES / "cases" / f"{name}.zmx"))
    result = higher_order_aberrations(system)
    assert result.surfaces == tuple(range(1, len(reference["surfaces"]) + 1))
    assert not result.reconciled
    for name, row in (result.transverse | result.waves).items():
        expected = [surface[name] for surface in reference["surfaces"]]
        np.testing.assert_allclose(row, expected, rtol=1e-10, atol=1e-14)
        assert row.sum() == pytest.approx(reference["sum"][name], rel=1e-10, abs=1e-14)


def test_higher_order_refuses_fold():
    with pytest.raises(NotImplementedError, match="centred"):
        higher_order_aberrations(OpticalSystem(zmx.parse(FIXTURES / "cases" / "folded.zmx")))
