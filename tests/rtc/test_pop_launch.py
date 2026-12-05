import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc.pop.launch import launch
from rtc.pop.settings import PopSettings
from rtc.pop.zbf import read_beam


ROOT = Path(__file__).parents[1] / "fixtures/rtc/pop/sources"


@pytest.mark.parametrize("name", [
    "waist", "waist_peak", "waist_joint", "angle", "size_angle", "astigmatic", "astigmatic_joint",
    "tophat", "hermite", "truncated", "truncated_64", "truncated_other", "laguerre", "coherent",
    "incoherent", "polarized", "truncated_swap", "astigmatic_joint_swap",
])
def test_launch_against_opticstudio_complex_field_and_sampling(name):
    d = json.loads((ROOT / f"{name}.json").read_text(encoding="utf8"))
    jx, jy, px, py = d.get("jones_xy_phase_deg", (1., 0., 0., 0.))
    settings = PopSettings(start=d["surface"], source="Laguerre" if d["type"] == "DLL" else d["type"],
                           parameters=tuple(d["parameters"]), width=(d["x_width"], d["y_width"]),
                           sampling=(d["sampling"],) * 2, separate_xy=d["separate_xy"],
                           polarization=d["use_polarization"], multimode_lines=tuple(d.get("zmm", ())),
                           jones=(jx*np.exp(1j*math.radians(px)), jy*np.exp(1j*math.radians(py))),
                           input_power=d["input_power"], peak_irradiance=d["peak_irradiance"])
    native, _ = read_beam(ROOT / f"{name}.zbf", surface=d["surface"], input_power=1.)
    measured = launch(settings, d["wave_um"] * .001, native.index)
    assert measured.surface == native.surface
    for key in ("pilot_x", "pilot_y"):
        assert vars(getattr(measured, key)) == pytest.approx(vars(getattr(native, key)), rel=1e-9, abs=1e-10)
    for key in ("ex", "ey"):
        expected = getattr(native.field, key)
        component = getattr(measured.field, key)
        if expected is None:
            assert component is None
        else:
            assert np.linalg.norm(component - expected) <= 1e-6 * np.linalg.norm(expected)
    auto = launch(replace(settings, width=None), d["wave_um"] * .001, native.index)
    assert (auto.field.dx * settings.sampling[0], auto.field.dy * settings.sampling[1]) == pytest.approx(
        d["auto_widths"], rel=1e-10)


def test_default_launch_matches_fresh_opticstudio_analysis():
    d = json.loads((ROOT / "defaults.json").read_text(encoding="utf8"))
    defaults = PopSettings()
    beam = launch(defaults, .0005876)
    field = beam.field
    ny, nx = field.ex.shape
    assert d["sampling"] == [f"S_{n}x{n}" for n in (nx, ny)]
    assert (nx * field.dx, ny * field.dy) == tuple(d["widths"])
    assert (beam.pilot_x.waist, beam.pilot_y.waist) == tuple(d["beam_parameters"][:2])
    assert (np.abs(field.ex)**2).max() == pytest.approx(d["peak_irradiance"])
    assert defaults.start == d["start_end"][0]
    assert defaults.receiver_waists is None


def test_unsupported_source_and_zero_sampled_power_are_explicit():
    with pytest.raises(NotImplementedError, match="unsupported POP beam source"):
        launch(PopSettings(source="unknown"), .0005876)
    with pytest.raises(ValueError, match="zero sampled power"):
        launch(PopSettings(source="TopHat", parameters=(.01, .01, 100., 100.)), .0005876)
