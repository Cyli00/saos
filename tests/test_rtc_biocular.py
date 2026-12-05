"""双眼会聚、垂直偏差及不同波长、输入坐标的 OpticStudio 回放。"""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.biocular import biocular_angles
from saos.backend.rtc import RtcBackend


TRUTH = Path(__file__).parent / "fixtures" / "rtc" / "rays" / "sequential_biocular.json"


def test_biocular_recorded_columns(tmp_path):
    data = json.loads(TRUTH.read_text(encoding="utf8"))
    path = tmp_path / "sequential_biocular.zmx"
    path.write_text(data["zmx"], encoding="utf8")
    backend = RtcBackend(path, standalone=True)
    for name, left, right, args, expected in data["operands"]:
        assert backend.operand(name, left, right, args) == pytest.approx(expected, abs=1e-6, rel=0)
    assert backend.current_configuration() == 1


def test_biocular_requires_both_configurations():
    data = json.loads(TRUTH.read_text(encoding="utf8"))
    flat = replace(zmx.parse_text(data["zmx"]), num_configs=1, mce=[])
    with pytest.raises(NotImplementedError, match="two configurations"):
        biocular_angles(flat, 1, 2, 1, 2)


def test_biocular_rejects_obscured_eye():
    data = json.loads(TRUTH.read_text(encoding="utf8"))
    lens = zmx.parse_text(data["zmx"])
    surface = lens.surface(2)
    surface.aperture_code, surface.ap_min, surface.ap_max = 1, 0.5, 5.0
    with pytest.raises(ValueError, match="vignetted"):
        biocular_angles(lens, 1, 2, 0.0, 0.0)
