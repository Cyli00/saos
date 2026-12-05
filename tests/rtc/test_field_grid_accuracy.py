"""用真机操作数与像面主光线回放网格全精度值及出瞳迭代边界。"""

import gzip
import json
from pathlib import Path

import pytest

from rtc import zmx
from rtc.analysis.distortion import grid_distortion
from rtc.operands import Operands
from rtc.system import OpticalSystem
from rtc_accuracy import assert_reconciled

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
TRUTH = json.loads(gzip.decompress((FIXTURES / "rtc" / "gaps" / "field-grid-pupils.json.gz").read_bytes()))


def geometry_lens(name):
    data = json.loads((FIXTURES / "rtc" / "geometry" / (name + ".json")).read_bytes())
    return zmx.parse_text(data["zmx"]) if "zmx" in data else zmx.parse(FIXTURES / "cases" / "folded.zmx")


@pytest.mark.parametrize("case", TRUTH["charts"])
def test_grid_coordinates_and_smia(case):
    if case in ("folded", "sequential_explicit"):
        lens = geometry_lens(case)
    else:
        data = json.loads((FIXTURES / "rtc" / "rays" / (case + ".json")).read_bytes())
        lens = zmx.parse_text(data["zmx"]) if "zmx" in data else zmx.parse(FIXTURES / "cases" / (case + ".zmx"))
    for chart in TRUTH["charts"][case]:
        options = chart["options"]
        grid = grid_distortion(lens, wave=options.get("Wavelength"), ref_field=options.get("Field", 0),
                               grid_number=options.get("GridNumber", 5), field_width=options.get("FieldWidth", 0.),
                               aspect=options.get("Aspect", 1.))
        assert_reconciled("mm", grid.matrix, chart["matrix"])
        assert_reconciled("mm", grid.reference.reshape(-1, 2), chart["reference"])
        assert_reconciled("mm", grid.actual.reshape(-1, 2), chart["actual"])
        assert_reconciled("percent", grid.smia_tv, chart["smia"])


@pytest.mark.parametrize("name,position,diameter", TRUTH["pupils"])
def test_posed_pupil_operands(name, position, diameter):
    system = OpticalSystem(geometry_lens(name))
    operands = Operands(system)
    assert_reconciled("mm", operands.expp(), position)
    if system.posed_exit_probe:
        assert_reconciled("mm", operands.expd(), diameter)


def test_pupil_near_projection_iteration_boundaries():
    for name, shift, field, tilt, position, diameter in TRUTH["pressure"]:
        lens = geometry_lens(name)
        if field is not None:
            lens.fields = [(0., 0., 1.), (0., field, 1.)]
            lens.num_fields = 2
        if tilt is not None:
            lens.surface(2).params = {2: .35, 3: 12., 4: tilt}
        lens.surfaces[-2].thickness += shift
        system = OpticalSystem(lens)
        operands = Operands(system)
        assert_reconciled("mm", operands.expp(), position)
        if system.posed_exit_probe:
            assert_reconciled("mm", operands.expd(), diameter)
