"""多场复色调焦终点与真机工具的差距，以及角度无敏感度时的结果。"""

import json
from pathlib import Path

import pytest

from rtc import zmx
from rtc.quick import quick_adjust, quick_focus

FIXTURES = Path(__file__).parents[1] / "fixtures" / "rtc" / "utils"


@pytest.mark.parametrize("name", ["quick_sequential", "quick_iris", "quick_reflective", "quick_folded",
                                  "variant_sequential_axial", "variant_sequential_axial_asphere"])
def test_spot_focus_minimum_and_quick_adjust(name):
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    before = lens.surfaces[-2].thickness
    for trial in data["experiments"].values():
        params = trial["params"]
        if trial["operation"] == "focus" and params["criterion"].startswith("SpotSize"):
            result = quick_focus(lens, **params)
        elif trial["operation"] == "adjust" and params["parameter"] == "Thickness" and params["surface"] == lens.surfaces[-2].index:
            if params["criterion"].startswith("Angular") and lens.surfaces[-2].solves:
                continue
            result = quick_adjust(lens, **params)
        else:
            continue
        assert result.surface == lens.surfaces[-2].index
        if params["criterion"].startswith("Angular"):
            assert result.reconciled
            assert result.value == trial["result"]
        else:
            assert not result.reconciled
            assert result.value == pytest.approx(trial["result"], rel=5e-7)
    assert lens.surfaces[-2].thickness == before


@pytest.mark.parametrize("name", ["quick_mixed", "quick_non_sequential"])
def test_quick_focus_refuses_nonsequential_groups(name):
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    with pytest.raises(NotImplementedError, match="sequential"):
        quick_focus(zmx.parse_text(data["zmx_before"]))


@pytest.mark.parametrize("name", ["quick_iris", "quick_reflective", "quick_folded", "quick_sequential", "variant_sequential_axial"])
def test_wavefront_minimum_and_commercial_endpoint(name):
    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    for trial in data["experiments"].values():
        if trial["params"]["criterion"] != "RMSWavefront":
            continue
        result = quick_focus(lens, **trial["params"])
        assert result.value == pytest.approx(trial["result"], abs=.003)
        assert result.rms_after < result.rms_before
        assert not result.reconciled


@pytest.mark.parametrize("criterion", ["AngularRadial", "AngularXOnly", "AngularYOnly", "SpotSizeRadial"])
def test_radius_minimum_and_commercial_endpoint(criterion):
    data = json.loads((FIXTURES / "quick_folded.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    trial = data["experiments"][f"adjust_Radius_{criterion}"]
    result = quick_adjust(lens, **trial["params"])
    assert result.rms_after < result.rms_before
    assert result.value == pytest.approx(trial["result"], abs=1e-5)
    assert not result.reconciled


def test_intermediate_evaluation_with_disagreeing_commercial_endpoint():
    data = json.loads((FIXTURES / "variant_sequential_axial.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    trial = data["experiments"]["adjust_at_glass"]
    result = quick_adjust(lens, **trial["params"])
    assert result.value < trial["result"]
    assert result.rms_after < result.rms_before
    assert not result.reconciled


def test_intermediate_thickness_and_curved_image():
    data = json.loads((FIXTURES / "quick_sequential.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    lens.surfaces[-2].solves.clear()
    lens.surfaces[-1].curvature = .01
    for result in (quick_adjust(lens, 1, "Thickness", "AngularRadial", evaluate_surface=3),
                   quick_focus(lens, "SpotSizeRadial")):
        assert result.rms_after < result.rms_before
        assert not result.reconciled


@pytest.mark.parametrize("name", ["quick_iris", "quick_reflective", "variant_sequential_afocal"])
def test_afocal_constant_angles_do_not_determine_native_focus_spacing(name):
    from rtc.system import OpticalSystem
    from rtc.trace import trace

    data = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    lens = zmx.parse_text(data["zmx_before"])
    flags = lens.raw["FTYP"].split()
    flags[7] = "1"
    lens.raw["FTYP"] = " ".join(flags)
    row = lens.surfaces[-2]
    assert not row.solves
    traced = trace(OpticalSystem(lens), 0., .5)
    intercept = traced.z[0, -2] - traced.y[0, -2]*traced.n[0, -2]/traced.m[0, -2]
    if name == "variant_sequential_afocal":
        for trial in data["experiments"].values():
            if trial["operation"] == "focus" and trial["params"]["criterion"].startswith("SpotSize"):
                assert trial["result"] == pytest.approx(intercept, abs=1e-10)
                assert abs(trial["result"]-row.thickness) > 1
    else:
        probe = data["afocal_spacing"]
        assert probe["before"] == probe["result"] == row.thickness
        assert probe["half_pupil_intercept"] == pytest.approx(intercept, abs=1e-10)
        assert abs(probe["result"]-intercept) > .01
    row.thickness += 1
    shifted = trace(OpticalSystem(lens), 0., .5)
    assert shifted.m[0, -1] == pytest.approx(traced.m[0, -1], abs=1e-14)
    assert shifted.n[0, -1] == pytest.approx(traced.n[0, -1], abs=1e-14)
    with pytest.raises(NotImplementedError, match="afocal"):
        quick_focus(lens)
