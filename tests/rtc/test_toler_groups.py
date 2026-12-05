import json
from pathlib import Path

import numpy as np
import pytest

from rtc import solves, zmx
from rtc.system import OpticalSystem
from rtc.tolerance.perturb import perturb_many
from rtc.tolerance.rows import Row
from rtc.trace import trace


FIXTURES = Path(__file__).parents[1] / "fixtures"
TRUTH = FIXTURES / "rtc" / "toler" / "perturb" / "element_layouts.json"


@pytest.mark.parametrize("case", ["shared_end", "shared_start", "single", "single_inside"])
def test_element_return_solves_and_image_rays(case):
    native = json.loads(TRUTH.read_text())["cases"][case]
    source = zmx.parse(FIXTURES / "cases" / "sequential.zmx")
    samples = [(native["sample"], native["values"], True)]
    if "sensitivity_max" in native:
        samples.append((native["sensitivity_max"], [.069], False))
    for shot, values, monte in samples:
        changes = [(Row(op, first, last, -.056, .069), value, .543)
                   for (op, first, last), value in zip(native["entries"], values, strict=True)]
        lens = perturb_many(source, changes, monte_carlo=monte)
        for surface, record in zip(lens.surfaces, shot["surfaces"], strict=True):
            assert (surface.index, surface.type, surface.comment, surface.glass) == (
                record["surface"], record["type"], record["comment"], record["glass"])
            assert surface.raw.get("HIDE") == record["hide"]
            assert surface.raw.get("SLAB") == record["slab"]
            assert surface.thickness == pytest.approx(float(record["thickness"]), abs=1e-12, rel=1e-14)
            assert surface.params == pytest.approx({int(k): v for k, v in record["params"].items()}, abs=1e-14)
            assert surface.solves.keys() == record["solves"].keys()
            for col, solve in surface.solves.items():
                if col == "material":
                    assert (solve.kind, solve.reference) == ("SurfacePickup", int(record["solves"][col].split()[1]))
                else:
                    assert solves.record(col, solve) == record["solves"][col]
        rays = np.asarray(shot["rays"])
        for wave in set(rays[:, 0].astype(int)):
            t = rays[rays[:, 0] == wave]
            system = OpticalSystem(lens, lens.active_wavelengths[wave - 1][0])
            result = trace(system, t[:, 3], t[:, 4], t[:, 1], t[:, 2])
            np.testing.assert_array_equal(result.error, t[:, 5])
            np.testing.assert_array_equal(result.vig, t[:, 6])
            good = result.error == 0
            for k, name in enumerate("xyzlmn", 7):
                np.testing.assert_allclose(getattr(result, name)[good, -1], t[good, k], atol=1e-9, rtol=0)
