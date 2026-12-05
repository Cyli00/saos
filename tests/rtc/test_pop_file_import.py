from pathlib import Path

import numpy as np
import pytest

from rtc.pop import read_beam


@pytest.mark.parametrize("recording", ["file", "file_text"])
def test_native_pop_file_import_keeps_both_absolute_jones_components(recording):
    root = Path(__file__).parents[1] / "fixtures/rtc/pop"
    initial, _ = read_beam(root / "polarized/s4.zbf", input_power=1.)
    native, _ = read_beam(root / f"sources/{recording}.zbf", input_power=1.)
    assert (native.field.dx, native.field.dy) == (initial.field.dx, initial.field.dy)
    for recovered, source in ((native.field.ex, initial.field.ex), (native.field.ey, initial.field.ey)):
        assert np.linalg.norm(recovered-source) < 1e-12*np.linalg.norm(source)
