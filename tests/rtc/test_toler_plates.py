from pathlib import Path

import pytest

from rtc import zmx
from rtc.tolerance.plates import Plate, fit_plates, read_plates
from saos.backend.rtc import RtcBackend


CASE = Path(__file__).resolve().parents[1] / "fixtures/cases/sequential.zmx"


def design():
    lens = zmx.parse(CASE)
    image_gap = lens.surface(3)
    image_gap.solves.clear()
    image_gap.solve_thickness = 1
    image_gap.raw["VDSZ"] = "VDSZ"
    image_gap.thickness += .25
    lens.surface(1).solve_radius = 1
    lens.mfe = [zmx.MFERow("EFFL", [0, 2, 0, 0, 0, 0, 100., 1]),
                zmx.MFERow("REAY", [4, 2, 0., 0., 0., .75, 0, 20])]
    return lens


def test_tpd_and_optical_reoptimization(tmp_path):
    path = tmp_path / "factory.tpd"
    path.write_text("! vendor\nsmall 61.26 4 -1\nwrong 61.27 20 1\nlarge_sag 12 20 -1\nchosen 62 0 -1\n",
                    encoding="utf-16")
    lens = design()
    starting_gap = lens.surface(3).thickness
    report = fit_plates(lens, read_plates(path), method="best_to_worst", cycles=5)
    assert report.optimized_start_merit < report.initial_merit
    match, = report.matches
    assert match.variable == "1.curvature"
    assert match.parts == ("chosen",)
    assert match.radius == 62.
    assert match.merit_after_optimization < match.merit_after_substitution
    assert report.lens.surface(1).radius == pytest.approx(62.)
    assert report.lens.surface(3).thickness != pytest.approx(starting_gap)
    assert report.merit == pytest.approx(RtcBackend.from_lens(report.lens).merit_value(), rel=1e-12)
    assert RtcBackend.from_lens(report.lens).variables() == ["3.thickness"]
    assert lens.surface(3).thickness == starting_gap
    assert lens.surface(1).solve_radius == 1


def test_fit_all_runs_prescribed_orders_and_selects_lowest_merit():
    lens = design()
    lens.surface(3).solve_radius = 1
    plates = [Plate("281", 61.265, 0., 0), Plate("369", 129.985, 0., 0)]
    results = {method: fit_plates(lens, plates, method=method, cycles=1)
               for method in ("short_to_long", "long_to_short", "best_to_worst", "worst_to_best")}
    assert results["short_to_long"].matches[0].variable == "1.curvature"
    assert results["long_to_short"].matches[0].variable == "3.curvature"
    best = fit_plates(lens, plates, cycles=1)
    assert best.merit == pytest.approx(min(r.merit for r in results.values()), abs=1e-13)
    assert len(best.matches) == 2
    assert not best.unmatched


def test_no_match_keeps_unfitted_radius_variable():
    lens = design()
    result = fit_plates(lens, [Plate("too-small", 60., 3., 0)], method="long_to_short", cycles=1)
    assert result.unmatched == ("1.curvature",)
    assert not result.matches
    assert result.lens.surface(1).solve_radius == 1


@pytest.mark.parametrize("configs", [1, 2])
def test_configured_curvature_is_fixed_in_its_own_cell(configs):
    lens = design()
    lens.surface(1).solve_radius = 0
    lens.num_configs = configs
    lens.mce = [zmx.MCEOperand("CRVT", 1, config, lens.surface(1).curvature, [float(config == 1)]) for config in range(1, configs+1)]
    lens._cells_size = -1
    result = fit_plates(lens, [Plate("p62", 62., 0., 0)], method="short_to_long", cycles=1)
    match, = result.matches
    assert match.variable == "config.1.1"
    assert result.lens.mce[0].value == pytest.approx(1/62)
    assert result.lens.mce[0].solve_code == 0


def test_invalid_plate_input_or_cancelled_fit(tmp_path):
    path = tmp_path / "bad.tpd"
    path.write_text("P 45 0 3\n")
    with pytest.raises(ValueError, match="line 1"):
        read_plates(path)
    with pytest.raises(InterruptedError):
        fit_plates(design(), [Plate("p", 62, 0, -1)], should_cancel=lambda: True)
