import json
from pathlib import Path

import numpy as np
import pytest

from rtc.pop.operands import pop_data, pop_pixel
from rtc.pop.zbf import read_beam


TRUTH = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "pop"


@pytest.mark.parametrize("case", ["focusing", "sequential", "polarized", "space"])
def test_pop_operands_from_opticstudio_fields(case):
    root = TRUTH / case
    record = json.loads((root / "truth.json").read_bytes())
    for row in record["surfaces"]:
        plane, _ = read_beam(root / row["zbf"], input_power=record["input_power"])
        for code, pixel, expected in row["POPI"]:
            actual = pop_pixel(plane, code, pixel)
            assert actual == pytest.approx(expected, rel=1e-12, abs=1e-13), (row["surface"], code, pixel)
        for code, extra, expected in row["POPD"]:
            actual = pop_data(plane, code, extra, receiver_waists=record["receiver_waists"])
            if code == 29 and abs(expected) < 1e-8:
                # 有符号平方根使数值噪声放大；在原二阶矩单位内比较。
                actual, expected = (np.sign(v)*v*v for v in (actual, expected))
            assert actual == pytest.approx(expected, rel=1e-9, abs=1e-10), (row["surface"], code, extra)


def test_pop_receiver_disabled_and_unknown_selectors():
    plane, _ = read_beam(TRUTH / "focusing" / "s1.zbf", input_power=1.)
    for code in (0, 1, 2, 60, 61, 62, 63, 64):
        assert pop_data(plane, code) == 0.
    assert pop_pixel(plane, 9, 0) == 0.
    assert pop_pixel(plane, 0, -1) == 0.
    assert pop_pixel(plane, 0, plane.field.ex.size) == 0.


def test_registered_operands_propagate_through_prescription(tmp_path):
    from rtc.pop import PopSettings
    from saos.backend.rtc import RtcBackend

    root = TRUTH / "sequential"
    truth = json.loads((root / "truth.json").read_bytes())
    native = tmp_path / "lens.zmx"
    native.write_bytes((TRUTH.parents[1] / "cases" / "sequential.zmx").read_bytes())
    settings = PopSettings(wave=1, width=(4., 4.), waist=(.5, .5), input_power=1., receiver_waists=(.25, .25))
    backend = RtcBackend(native, standalone=True, pop_settings=settings)
    for row in truth["surfaces"]:
        surface = row["surface"]
        for code in (0, 1, 2, 3, 4, 6, 7, 11, 23, 25, 41, 60):
            extra, expected = next((x, v) for c, x, v in row["POPD"] if c == code)
            actual = backend.operand("POPD", surface, 2, [0, code, extra])
            assert actual == pytest.approx(expected, rel=1e-9, abs=1e-10), (surface, code)
        for code, pixel, expected in row["POPI"]:
            if pixel == 528:
                actual = backend.operand("POPI", surface, 2, [1, code, pixel])
                assert actual == pytest.approx(expected, rel=1e-6, abs=1e-9), (surface, code)
        for column, expected in enumerate(row["FICP"]):
            value = backend.operand("FICP", surface, 2, [column, 1])
            assert value == pytest.approx(expected, rel=1e-9, abs=1e-10), (surface, column)


@pytest.mark.parametrize("case", ["space", "sequential"])
def test_default_pop_settings_and_unreadable_sidecar(tmp_path, case):
    from saos.backend.rtc import RtcBackend
    from saos.protocol import ErrorCode, SaosError

    root = TRUTH / case
    truth = json.loads((root / "truth.json").read_bytes())
    native = tmp_path / f"{case}.zmx"
    source = root / native.name if case == "space" else TRUTH.parents[1] / "cases" / native.name
    native.write_bytes(source.read_bytes())
    backend = RtcBackend(native, standalone=True)
    for code, expected in zip((3, 4), truth["defaults"], strict=True):
        assert backend.operand("POPD", 0, 2, [0, code]) == pytest.approx(expected, rel=1e-9)
    assert backend.operand("POPI", 0, 2, [0, 0, 0]) == pytest.approx(truth["default_popi"], rel=1e-9, abs=1e-15)
    native.with_suffix(".CFG").write_bytes(b"native analysis settings")
    with pytest.raises(SaosError) as error:
        backend.operand("POPI", 0, 2, [1, 0, 528])
    assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED

def test_inverse_energy_native_stopping_rule():
    truth = json.loads((TRUTH / "controls" / "energy.json").read_bytes())
    plane, _ = read_beam(TRUTH / "focusing" / "s1.zbf", input_power=1.)
    for fraction, radius in truth["fraction_radius"]:
        actual = pop_data(plane, truth["code"], fraction)
        if radius is None:
            assert np.isnan(actual)
        else:
            assert actual == pytest.approx(radius, rel=1e-9, abs=1e-13), fraction
