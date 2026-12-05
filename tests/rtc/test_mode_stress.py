import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc_accuracy import assert_reconciled
from saos.backend.rtc import AUTO_SEMI, RtcBackend


FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc"
CASES = json.loads((FIXTURES / "gaps" / "mode-stress.json").read_bytes())["cases"]


@pytest.mark.parametrize("name,native,by_surface", [
    pytest.param(name, native, rows, id=name, marks=pytest.mark.xfail(strict=True, raises=AssertionError,
                 reason="The rear stop iteration exceeds the OpticStudio position tolerance")
                 if name.startswith("reflective-behind-") else ()) for name, native, rows in CASES
])
def test_native_field_and_stop_stress(tmp_path, name, native, by_surface):
    path = tmp_path / "stress.zmx"
    path.write_text(native, encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    if not name.startswith("reflective-behind-"):
        assert not any("finite real image height" in item for item in backend.unverified())
    for surface, rows in by_surface.items():
        r = np.asarray(rows)
        traced = backend.trace_batch(r[:, :5], int(surface))
        np.testing.assert_array_equal(traced.error, r[:, 5])
        np.testing.assert_array_equal(traced.vignette, r[:, 6])
        assert_reconciled("direction_cosine", np.column_stack((traced.l, traced.m, traced.n)), r[:, 10:13])
        assert_reconciled("mm", np.column_stack((traced.x, traced.y, traced.z)), r[:, 7:10])


@pytest.mark.parametrize("name,agrees", [
    ("real_image_height-radial-85", True), ("real_image_height-rectangular-85", True),
    ("vignette-angle-rectangular-OXY", False), ("vignette-angle-rectangular-XYO", False),
    ("vignette-paraxial_image_height-radial-OYX", False), ("vignette-paraxial_image_height-rectangular-OYX", False),
])
def test_automatic_semi_diameters_reflect_the_measured_limits(tmp_path, name, agrees):
    native = json.loads((FIXTURES / "modes" / f"{name}.json").read_bytes())["zmx"]
    path = tmp_path / "sizes.zmx"
    path.write_text(native, encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    assert (AUTO_SEMI not in backend.unverified()) == agrees
    actual, expected = [], []
    for surface in zmx.parse_text(native).surfaces[1:]:
        if not surface.semi_fixed:
            actual.append(backend.get_param(f"{surface.index}.semi_diameter"))
            expected.append(surface.semi_diameter)
    if agrees:
        assert_reconciled("mm", actual, expected)
    else:
        with pytest.raises(AssertionError, match="mm"):
            assert_reconciled("mm", actual, expected)
