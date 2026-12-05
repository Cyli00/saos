"""用 OpticStudio 的原生处方与 MFE 实际读数回放厚度、口径和材料约束。"""

import json
from pathlib import Path

import pytest

from rtc.material import catalog_dir
from saos.backend.rtc import RtcBackend

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "optim"
pytestmark = pytest.mark.skipif(not any(p.stem.upper() == "SCHOTT" for p in catalog_dir().glob("*.[Aa][Gg][Ff]")), reason="需要 SCHOTT.AGF")


def _load(text, tmp_path):
    path = tmp_path / "probe.zmx"
    path.write_text(text, encoding="utf-16")
    backend = RtcBackend(None, standalone=True)
    backend.load(path)
    backend.merit_clear()
    return backend


def _assert_rows(backend, rows):
    backend.merit_clear()
    backend.merit_add([{"type": op, "params": params, "target": target} for op, params, target, _ in rows])
    for measured, (op, params, target, truth) in zip(backend.merit_rows(), rows, strict=True):
        assert measured["type"] == op
        assert measured["value"] == pytest.approx(truth, rel=1e-9, abs=3e-12), (op, params, target, measured)


@pytest.mark.parametrize("case", ["sequential", "model", "iris", "reflective", "asphere"])
def test_merit_rows_match_opticstudio(case, tmp_path):
    data = json.loads((FIXTURES / "constraints.json").read_text(encoding="utf-8"))["cases"][case]
    backend = _load(data["zmx"], tmp_path)
    _assert_rows(backend, data["rows"])


def test_radial_volume_cartesian_volume_and_perimeter_extrema(tmp_path):
    cases = json.loads((FIXTURES / "volume.json").read_text(encoding="utf-8"))["cases"]
    for data in cases.values():
        backend = _load(data["zmx"], tmp_path)
        _assert_rows(backend, data["rows"])


def test_each_glass_in_a_range_has_a_separate_optimization_constraint(tmp_path):
    data = json.loads((FIXTURES / "constraints.json").read_text(encoding="utf-8"))["cases"]["sequential"]
    backend = _load(data["zmx"], tmp_path)
    backend.vary(1, "thickness", True)
    backend.merit_add([{"type": "CTVA", "params": [1], "target": 2}, {"type": "MNEG", "params": [1, 3, 0.45], "target": 3}])
    g = backend.merit_jacobian()["constraints"]
    expected = [value - 3 for op, params, target, value in data["rows"]
                if op == "MNEG" and params in ([1, 1, 0.45], [2, 2, 0.45]) and target == 500]
    assert g["values"] == pytest.approx(expected)


def test_biconic_axes_and_thickness_across_configurations(tmp_path):
    data = json.loads((FIXTURES / "constraints_extra.json").read_text(encoding="utf-8"))
    backend = _load(data["zmx"], tmp_path)
    _assert_rows(backend, data["rows"])
    for op, (first, second), value in data["direct"]:
        assert backend.operand(op, first, second, []) == pytest.approx(value, rel=1e-9, abs=3e-12), (op, first, second)
    backend.select_configuration(2)
    assert backend.operand("ZTHI", 2, 2, []) == 3.0
    assert backend.current_configuration() == 2


def test_weighted_distance_to_catalog_for_each_model_glass(tmp_path):
    data = json.loads((FIXTURES / "glass_distance.json").read_text(encoding="utf-8"))
    _assert_rows(_load(data["zmx"], tmp_path), data["rows"])
