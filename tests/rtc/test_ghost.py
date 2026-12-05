"""重放 OpticStudio 的鬼像焦距、逐面数据与实光线。"""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.ghost import ghost_focus, ghost_path, ghost_surfaces
from rtc.analysis.ghost_energy import ghost_image, uncoated_reflectance
from rtc.system import OpticalSystem
from rtc.trace import trace

CASES = Path(__file__).resolve().parents[1] / "fixtures" / "cases"
TRUTH = CASES.parent / "rtc" / "beams"


def _data(case):
    return json.loads((TRUTH / f"ghost_{case}.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded"])
def test_double_reflections(case):
    data = _data(case)
    system = OpticalSystem(zmx.parse(CASES / f"{case}.zmx"))
    assert ghost_surfaces(system) == tuple(data["candidates"])
    image = len(system.items)
    rows = {(r.first, r.second): r for r in ghost_focus(system)}
    assert len(rows) == len(data["pairs"])
    for pair in data["pairs"]:
        turns = pair["first"], pair["second"]
        row = rows[turns]
        xy = np.array(pair["rays"])
        assert row.surface == image
        assert row.marginal_height == pytest.approx(xy[0, 1], rel=1e-9, abs=1e-13)
        assert row.chief_height == pytest.approx(xy[1, 1], rel=1e-9, abs=1e-13)
        shift = data["image_shift"]
        slope = np.diff(pair["shift_GPSY"])[0] * shift["n"] / np.diff(shift["thickness"])[0]
        assert row.marginal_slope == pytest.approx(slope, rel=1e-9)
        assert row.focus_distance == pytest.approx(-xy[0, 1] / slope, rel=1e-9)
        assert 1 / abs(row.focus_distance) == pytest.approx(pair["GPIM_mode1"], rel=1e-9)
        assert row.f_number == pytest.approx(1 / (2 * abs(slope)), rel=1e-9)
        unit_slope = np.diff(pair["unit_height_GPSY"])[0] * shift["n"] / np.diff(shift["thickness"])[0]
        assert abs(row.efl) == pytest.approx(1 / abs(unit_slope), rel=1e-9)
        hx, hy, px, py = np.array(data["ray_inputs"]).T
        path = ghost_path(system, *turns)
        block = trace(path.system, px, py, hx, hy)
        ok = block.error == 0
        np.testing.assert_allclose(np.column_stack((block.x[ok, -1], block.y[ok, -1])), xy[ok, 2:4], rtol=0., atol=1e-9)
        assert np.all(xy[~ok, 2:5] == 0.)


@pytest.mark.parametrize("case", ["sequential", "iris", "reflective", "folded"])
def test_single_reflections(case):
    system = OpticalSystem(zmx.parse(CASES / f"{case}.zmx"))
    rows = ghost_focus(system, bounces=1)
    data = _data(case)
    groups = data["make_double_pass"]
    hx, hy, px, py = np.array(data["ray_inputs"]).T
    for turn, group in groups.items():
        ray = trace(ghost_path(system, int(turn)).system, px, py, hx, hy)
        expected_rays = group["image_rays"]
        np.testing.assert_array_equal(ray.error, expected_rays["error"])
        np.testing.assert_array_equal(ray.vig, expected_rays["vignette"])
        for key in ("x", "y", "z", "l", "m", "n"):
            np.testing.assert_allclose(getattr(ray, key)[:, -1], expected_rays[key], rtol=0., atol=1e-9)
    expected = [(int(turn), s, h, u) for turn, group in groups.items()
                for s, h, u in group["return"]]
    assert len(rows) == len(expected)
    for row, (turn, surface, height, slope) in zip(rows, expected, strict=True):
        assert (row.first, row.second, row.surface) == (turn, None, surface)
        assert row.marginal_height == pytest.approx(height, abs=1e-12, rel=1e-9)
        assert row.marginal_slope == pytest.approx(slope, abs=1e-13, rel=1e-9)
        if surface == 1:
            rms = groups[str(turn)]["image_centroid_rms_um"]
            if rms is None:
                assert row.rms_radius is None
            else:
                assert row.rms_radius == pytest.approx(rms * .001, rel=1e-6)


def test_ghost_materials_around_an_immersed_mirror():
    probe = _data("reflective")["mirror_diagnostics"]
    hx, hy, px, py = probe["ray"]
    for sample in probe["cases"]:
        source = OpticalSystem(zmx.parse_text(sample["zmx"]))
        folded = ghost_path(source, sample["first"], sample["second"]).system
        ray = trace(folded, px, py, hx, hy)
        assert ray.y[0, -1] == pytest.approx(sample["GPRY"], abs=1e-9)
        incoming = 0.
        angles = []
        for k, item in enumerate(folded.items):
            _, _, dy = item.shape.sag(ray.x[0, k], ray.y[0, k])
            angles.append(abs(math.degrees(math.atan(incoming) + math.atan(dy))))
            incoming = ray.m[0, k] / ray.n[0, k]
        assert angles == pytest.approx(sample["GAOI"], abs=1e-9)


def _fresnel_angle(n1, n2, degrees):
    if n1 == n2:
        return 0.
    if degrees == 0.:
        return ((n1 - n2) / (n1 + n2)) ** 2
    a = math.radians(degrees)
    b = math.asin(n1 * math.sin(a) / n2)
    return ((math.sin(a - b) / math.sin(a + b)) ** 2 + (math.tan(a - b) / math.tan(a + b)) ** 2) / 2


def test_uncoated_irradiance_uses_the_incident_bundle():
    data = _data("sequential")
    sample = data["sampled_image"]
    result = ghost_image(OpticalSystem(zmx.parse(CASES / "sequential.zmx")),
                         sample["first"], sample["second"], density=sample["density"])
    indices = data["indices"]
    power, nominal = [], []
    for ray in sample["rows"]:
        nominal.append(math.prod(1 - _fresnel_angle(indices[i], indices[i+1], a) for i, a in enumerate(ray["RAID"])))
        a = ray["GAOI"]
        power.append((1 - _fresnel_angle(indices[0], indices[1], a[0])) * _fresnel_angle(indices[1], indices[2], a[1])
                     * _fresnel_angle(indices[1], indices[0], a[3]) * (1 - _fresnel_angle(indices[1], indices[2], a[5]))
                     * (1 - _fresnel_angle(indices[2], indices[3], a[6])))
    radii = []
    for key in ("nominal_xy", "ghost_xy"):
        xy = np.array([r[key] for r in sample["rows"]])
        radii.append(np.sqrt(np.sum((xy - xy.mean(axis=0)) ** 2) / len(xy)))
    assert result.ray_power == pytest.approx(power, rel=1e-9, abs=0.)
    assert result.nominal_power == pytest.approx(np.mean(nominal), rel=1e-9)
    assert result.nominal_rms == pytest.approx(radii[0], rel=1e-6)
    assert result.ghost_rms == pytest.approx(radii[1], rel=1e-6)
    assert result.irradiance_ratio == pytest.approx(np.mean(power) / np.mean(nominal) * (radii[0] / radii[1]) ** 2,
                                                     rel=1e-6, abs=0.)


def test_grazing_total_internal_reflection_and_uncoated_sensor():
    assert uncoated_reflectance(1.5, 1., [0., .3, 1.]) == pytest.approx([1., 1., .04])
    system = OpticalSystem(zmx.parse(CASES / "sequential.zmx"))
    assert ghost_image(system, 4, 2, density=3).irradiance_ratio == 0.
    with pytest.raises(ValueError):
        ghost_path(system, 2, 3)
