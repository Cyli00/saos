"""检查光束与光纤操作数经实际后端及已保存终面场入口求值。"""

import json
from pathlib import Path

import pytest

from rtc_accuracy import assert_reconciled
from rtc.analysis.fiber import fiber_coupling, na_from_mode_field
from saos.backend.rtc import RtcBackend
from saos.protocol import ErrorCode, SaosError


CASES = Path(__file__).parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "beams2"


def test_sequential_backend_delivers_skew_beam_and_fiber_operands(tmp_path):
    source = tmp_path / "lens.zmx"
    source.write_bytes((CASES / "sequential.zmx").read_bytes())
    backend = RtcBackend(source, standalone=True)
    assert backend.unreconciled(["FICL", "GBSW"]) == []
    skew = json.loads((TRUTH / "skew" / "sequential.json").read_text(encoding="utf-8"))
    args, values = skew["rows"][0]
    assert backend.operand("GBSW", *args[:2], args[2:]) == pytest.approx(values[1], rel=1e-9)
    data = json.loads((TRUTH / "fiber" / "sequential.json").read_text(encoding="utf-8"))
    for args, expected in data["FICL"]:
        if args[-2] == 0:
            assert backend.operand("FICL", *args[:2], args[2:]) == pytest.approx(expected, rel=1e-9, abs=1e-12)
    with pytest.raises(SaosError) as error:
        backend.operand("FICP", 0, 0, [0., 0.])
    assert error.value.code == ErrorCode.BACKEND_UNSUPPORTED


def test_mixed_native_pupil_integration_and_unavailable_nonsequential_analysis():
    d = json.loads((TRUTH / "fiber" / "mixed.json").read_text(encoding="utf-8"))
    for args, expected in d["FICL"]:
        sampling, wave, field, ignore, source, receiver, data, pol = args
        if data != 0:
            continue
        result = fiber_coupling(CASES / "mixed.zmx", wave=wave, sampling=16 << sampling, field=field, method="fast",
                                ignore_source=bool(ignore), polarization=bool(pol), source_na=source, receiver_na=receiver)
        assert result.coupling == pytest.approx(expected, rel=1e-9, abs=1e-12)
    with pytest.raises(NotImplementedError, match="non-sequential"):
        fiber_coupling(CASES / "non_sequential.zmx")


def test_ficl_argument_conventions_through_backend(tmp_path):
    lens = json.loads((TRUTH / "fiber" / "sequential_finite.json").read_bytes())["zmx"]
    source = tmp_path / "finite.zmx"
    source.write_bytes(lens.encode("utf-16"))
    backend = RtcBackend(source, standalone=True)
    for args, expected in json.loads((TRUTH / "fiber" / "operand_inputs.json").read_bytes())["FICL"]:
        tolerance = 1.08e-9 if args == [1, 2, 1, 0, .02, .02, 4, 0] else 1e-9
        actual = backend.operand("FICL", *args[:2], args[2:])
        assert_reconciled("fraction", actual, expected)
        assert actual == pytest.approx(expected, rel=tolerance, abs=1e-18)


def test_mixed_plate_misses_need_nonsequential_interactions(tmp_path):
    import re
    from rtc import zmx

    source = tmp_path / "mixed.zmx"
    text = zmx.decode_zmx_bytes((CASES / source.name).read_bytes())
    source.write_bytes(re.sub(r"(?m)^(\s*NSOD [1245] )[^\r\n]+", r"\g<1>0.01", text).encode("utf-16"))
    for method in ("fast", "huygens"):
        with pytest.raises(NotImplementedError, match="miss the rectangular NSC plate"):
            fiber_coupling(source, method=method)


def test_immersed_receiver_against_public_operand():
    from rtc import zmx
    from rtc.material import material_spec
    from rtc.system import OpticalSystem

    base = json.loads((TRUTH / "fiber" / "sequential_finite.json").read_bytes())
    for before, image, values in json.loads((TRUTH / "fiber" / "immersion.json").read_bytes())["rows"]:
        lens = zmx.parse_text(base["zmx"])
        lens.surface(3).material = material_spec(before)
        lens.surface(4).material = material_spec(image)
        system = OpticalSystem(lens, lens.wavelengths[1][0])
        settings = dict(sampling=32, receiver_na=.15, ignore_source=True)
        fast = fiber_coupling(system, method="fast", **settings)
        assert fast.coupling == pytest.approx(values[0], rel=1e-9, abs=1e-19)
        if before:
            with pytest.raises(NotImplementedError, match="immersed"):
                fiber_coupling(system, method="huygens", **settings)
        else:
            assert fiber_coupling(system, method="huygens", **settings).coupling == pytest.approx(values[1], rel=1e-9)


def test_mode_field_diameter_matches_the_receiver_na():
    import math

    na, index, wavelength = .15, 1.5168, .5876
    diameter = 2 * wavelength * .001 / (math.pi * index * math.tan(math.asin(na / index)))
    assert na_from_mode_field(wavelength, diameter, index=index) == pytest.approx(na)
