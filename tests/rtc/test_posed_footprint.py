"""在逐面光束足迹中核对 OpticStudio 双精度局部交点。"""

import json
import re
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.footprint import footprint
from saos.fast import field_points


@pytest.mark.parametrize("case", ["folded", "sequential_explicit"])
def test_posed_footprint_contains_recorded_local_intercepts(case):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    truth = json.loads((fixtures / "rtc" / "geometry" / f"{case}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(truth["zmx"]) if "zmx" in truth else zmx.parse(fixtures / "cases" / f"{case}.zmx")
    fields = field_points(lens)
    for surface in truth["surfaces"]:
        index = surface["index"]
        beam = footprint(lens, surface=index, density=20, wave=0)
        for ray, hit in zip(truth["rays"], surface["local"], strict=True):
            wave, hx, hy, _, _ = ray
            error, vignette, x, y = hit[:4]
            if error or 0 < vignette < index:
                continue
            field = fields.index((hx, hy)) + 1
            points = beam.xy[(beam.fields == field) & (beam.waves == wave)]
            distance = np.linalg.norm(points - [x, y], axis=1).min()
            assert distance <= 1e-9, (case, index, ray, distance)


@pytest.mark.parametrize("case", ["folded", "sequential_explicit"])
def test_posed_footprint_bounds_and_throughput(case):
    fixtures = Path(__file__).resolve().parents[1] / "fixtures"
    truth = json.loads((fixtures / "rtc" / "rays" / f"{case}_posed.json").read_text(encoding="utf-8"))
    source = fixtures / truth["source"]
    lens = zmx.parse(source) if source.suffix == ".zmx" else zmx.parse_text(json.loads(source.read_text(encoding="utf-8"))["zmx"])
    reports = [([None, 0, None, 0, 0], chart["text"]) for chart in truth["analyses"] if chart["analysis"] == "FootprintSettings"]
    reports.extend((row["settings"], row["text"]) for row in truth["footprints"])
    assert len(reports) > 1
    for (surface, field, wave, density, delete), report in reports:
        result = footprint(lens, surface=surface, field=field, wave=wave, density=("ring", 10, 15)[density], include_vignetted=not delete)
        values = dict(re.findall(r"(?m)^([A-Za-z ]+?)\s*=\s*([-+0-9E.]+)", report))
        measured = (*result.minimum, *result.maximum, result.max_radius)
        labels = ("Ray X Minimum", "Ray Y Minimum", "Ray X Maximum", "Ray Y Maximum", "Maximum Radius")
        for label, actual in zip(labels, measured, strict=True):
            printed = Decimal(values[label])
            rounding = 0.5 * 10.**printed.as_tuple().exponent
            assert actual == pytest.approx(float(printed), abs=rounding + 1e-9, rel=0)
        if density:
            assert 100 * result.fraction == pytest.approx(float(values["Percentage of rays through"]), rel=0, abs=.005)
