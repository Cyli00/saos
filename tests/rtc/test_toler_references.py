import json
from pathlib import Path

import pytest

from rtc import zmx
from rtc.tolerance.criteria import Criterion
from rtc.tolerance.engine import evaluate, plan
from rtc.tolerance.groups import layout
from rtc.tolerance.references import remap_references
from saos.backend import rtc_lens


FIXTURE = Path(__file__).parents[1] / "fixtures" / "rtc" / "toler" / "reports" / "merit_references.json"


@pytest.mark.parametrize("name", ["custom", "wizard"])
@pytest.mark.parametrize("criterion_name,kind", [("MeritFunction", "merit"), ("RMSSpotRadius", "spot")])
def test_tde_save_merit_references_and_criterion(name, criterion_name, kind, tmp_path):
    item = json.loads(FIXTURE.read_text(encoding="utf-8"))["runs"][name]
    lens = zmx.parse_text(item["nominal"])
    entries, _ = plan(lens)
    criterion = Criterion(kind)
    native = item["criteria"][criterion_name]
    nominal = native["criteria"][0]["nominal"]
    assert criterion(lens) == pytest.approx(nominal, rel=1e-7)
    for i, ((_, row, wave, _), result) in enumerate(zip(entries, native["rows"], strict=True)):
        for bound, change in zip((row.minimum, row.maximum), result["effect"][0], strict=True):
            value, _, trial = evaluate(lens, [(row, bound, wave)], criterion=criterion, compensation="none")
            assert value == pytest.approx(nominal + change, rel=1e-7)
            assert [r.raw.split() for r in trial.mfe] == [line.split() for line in item["mfe"][i]]
        output = tmp_path / "trial.zmx"
        rtc_lens.write(trial, output)
        assert zmx.parse(output).mfe == trial.mfe


def test_unmeasured_reference_type_is_refused_without_modifying_the_table():
    item = json.loads(FIXTURE.read_text(encoding="utf-8"))["runs"]["custom"]
    lens = zmx.parse_text(item["nominal"])
    lens.mfe.append(zmx.MFERow("UDOC", raw="UDOC 1 2"))
    original = [row.raw for row in lens.mfe]
    _, positions, gaps = layout(len(lens.surfaces), [(1, 3)])
    with pytest.raises(NotImplementedError, match="UDOC"):
        remap_references(lens, positions, gaps)
    assert [row.raw for row in lens.mfe] == original
