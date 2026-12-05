import json
from pathlib import Path

import numpy as np
import pytest

from saos.backend.rtc import RtcBackend

STATE = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "operands" / "state"


def replay(backend, group):
    backend.merit_clear()
    backend.merit_append([dict(zip(("type", "params", "target", "weight"), row[:4])) for row in group["rows"]])
    actual = {r["row"]: r for r in backend.merit_rows()}
    for i, row in enumerate(group["rows"], 1):
        if row[4] == "BLNK":
            assert i not in actual
        elif row[4] != "CONF":
            value = actual[i]["value"]
            if isinstance(row[5], str):
                assert value is None
            else:
                assert value == pytest.approx(row[5], rel=1e-9, abs=1e-12)
                assert actual[i]["contribution"] == pytest.approx(row[6], rel=2e-9, abs=1e-12)
    assert backend.merit_value() == pytest.approx(group["merit"], rel=1e-9)


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_multi_configuration_cells_and_disabled_operand(case):
    groups = json.loads((STATE / f"{case}.json").read_bytes())["groups"]
    backend = RtcBackend(STATE / f"{case}.zmx", standalone=True)
    for name in ("mce", "mce_bounds", "off"):
        replay(backend, groups[name])
        assert backend.current_configuration() == 1


def test_derivative_of_remote_mce_cell_and_boundaries():
    backend = RtcBackend(STATE / "sequential.zmx", standalone=True)
    backend.vary_config([1], [2], True)
    backend.merit_clear()
    backend.merit_append([{"type": op, "params": [1, j], "target": 8.} for op, j in
                          (("MCOV", 1), ("MCOV", 2), ("MCOG", 2), ("MCOL", 2))])
    report = backend.merit_jacobian()
    np.testing.assert_allclose(report["jacobian"], [[0.], [1.]], atol=1e-9)
    np.testing.assert_allclose(report["constraints"]["jacobian"], [[1.], [-1.]], atol=1e-9)
    assert backend.current_configuration() == 1
    assert not report["differenced_rows"]


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_intermediate_image_and_paraxial_refocus_restore_lens(case):
    groups = json.loads((STATE / f"{case}.json").read_bytes())["groups"]
    backend = RtcBackend(STATE / f"{case}.zmx", standalone=True)
    initial = backend.surfaces()
    for name in ("image0", "image1"):
        replay(backend, groups[name])
        assert backend.surfaces() == initial
        assert backend.current_configuration() == 1


@pytest.mark.parametrize("case", ["sequential", "iris"])
def test_native_state_controls_and_denominator(case):
    groups = json.loads((STATE / f"{case}.json").read_bytes())["groups"]
    probes = json.loads((STATE / f"{case}_checks.json").read_bytes())["groups"]
    backend = RtcBackend(STATE / f"{case}.zmx", standalone=True)
    for name in ("prim", "prim_first", "fields"):
        replay(backend, groups[name])
    for name, group in probes.items():
        if name != "field_table":
            replay(backend, group)
    group = probes["field_table"]
    selected = [row for row in group["rows"] if row[0] != "CENY"]
    backend.merit_clear()
    backend.merit_append([dict(zip(("type", "params", "target", "weight"), row[:4])) for row in selected])
    for row, truth in zip(backend.merit_rows(), selected, strict=True):
        if truth[0] == "TFNO":
            assert row["value"] == pytest.approx(truth[5], rel=1e-9)


def test_refocused_image_sensitivity_follows_current_configuration_cell():
    backend = RtcBackend(STATE / "sequential.zmx", standalone=True)
    backend.vary_config([1], [1], True)
    backend.merit_clear()
    backend.merit_append([{"type": "IMSF", "params": [2, 1]}, {"type": "TOTR"},
                          {"type": "IMSF"}, {"type": "MCOV", "params": [1, 1]}])
    report = backend.merit_jacobian()
    key = report["variables"][0]
    v = backend.get_param(key)
    def measure(x):
        backend.set_param(key, x)
        return np.array([r["value"] or 0. for r in backend.merit_rows()])
    delta = 1e-5
    central = (measure(v+delta) - measure(v-delta))/(2.*delta)
    backend.set_param(key, v)
    np.testing.assert_allclose(np.array(report["jacobian"])[:, 0], central[[i-1 for i in report["rows"]]], rtol=1e-6, atol=1e-8)
