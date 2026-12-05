"""断点和面自身偏心倾斜的切向，对照直接改变处方后普通追迹的中心差分。"""

import copy
import json
from dataclasses import replace

import numpy as np
import pytest

import omnibus
from case_variants import CASES
from rtc import adtrace, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace

PARAMETERS = ("decenter_x", "decenter_y", "tilt_x", "tilt_y", "tilt_z")
RAY_COLUMNS = ("x", "y", "z", "l", "m", "n", "opl")


@pytest.mark.parametrize(("aiming", "finite", "centered"), [
    (0, False, False), (1, False, False), (2, False, False), (2, True, False), (0, False, True),
])
def test_geometry_jacobian_at_each_surface(aiming, finite, centered):
    lens = omnibus.tilted_lens()
    lens.ray_aiming = aiming
    if finite:
        lens.surface(0).thickness = 90.0
    terms = [(2, "before"), (4, "before"), (4, "after")]
    if centered:
        lens.surface(2).type = "STANDARD"
        lens.surface(2).params.clear()
        lens.surface(3).reverse_after = False
        lens.surface(3).before = lens.surface(5).before = lens.surface(5).after = None
    else:
        terms.insert(0, (1, "param"))
        lens.surface(2).params[6] = 1
    variables = [adtrace.Variable(item, field, number) for item, field in terms for number in range(1, 6)]
    system = OpticalSystem(lens, allow_unverified=True)
    values = [v.value(system) for v in variables]
    px, py = np.array([0.0, 0.37, -0.63]), np.array([0.0, -0.45, 0.28])
    field = (0.35, 0.75)
    base = trace(system, px, py, *field)
    result = adtrace.trace_ad(system, px, py, variables, values, *field)
    assert not base.error.any() and not result.error.any()
    if aiming:
        stop = base.at(5)
        np.testing.assert_allclose(stop["x"], px * 2, rtol=0, atol=1e-9)
        np.testing.assert_allclose(stop["y"], py * 2, rtol=0, atol=1e-9)
    actual = np.stack([[result.at(s)[key].d for key in RAY_COLUMNS] for s in base.surface_index])
    for surface in base.surface_index:
        for key in RAY_COLUMNS:
            np.testing.assert_allclose(result.at(surface)[key].v, base.at(surface)[key], rtol=0, atol=1e-12)
    h = 1e-5
    for column, (variable, value) in enumerate(zip(variables, values)):
        shifted = []
        for delta in (h, -h):
            changed = copy.deepcopy(lens)
            surface = changed.surface(system.items[variable.item].index)
            if variable.field == "param":
                surface.params[variable.param] = value + delta
            else:
                transform = getattr(surface, variable.field) or zmx.TiltDecenter()
                setattr(surface, variable.field, replace(transform, **{PARAMETERS[variable.param - 1]: value + delta}))
            rays = trace(OpticalSystem(changed, allow_unverified=True), px, py, *field)
            assert not rays.error.any()
            shifted.append(np.stack([getattr(rays, key).T for key in RAY_COLUMNS], axis=1))
        expected = (shifted[0] - shifted[1]) / (2 * h)
        assert np.abs(expected).max() > 1e-4, variable
        np.testing.assert_allclose(actual[:, :, column], expected, rtol=1e-5, atol=1e-7, err_msg=str(variable))


def test_fold_mirror_angle_and_exit_frame_have_opposite_direction_sensitivities():
    system = OpticalSystem(zmx.parse(CASES / "folded.zmx"))
    angles = [adtrace.Variable(item, "param", 3) for item in (1, 3)]
    traced = adtrace.trace_ad(system, [0], [0], angles, [v.value(system) for v in angles])
    mirror = traced.at(3)
    outgoing = traced.at(4)
    np.testing.assert_allclose([mirror["m"].v[0], mirror["n"].v[0]],
                               [-np.sqrt(0.5), np.sqrt(0.5)], rtol=0, atol=1e-14)
    np.testing.assert_allclose([outgoing["m"].v[0], outgoing["n"].v[0]], [0, 1], rtol=0, atol=1e-14)
    np.testing.assert_allclose(outgoing["m"].d[:, 0], np.deg2rad([-1, 1]), rtol=0, atol=1e-14)


def test_pre_stop_break_jacobian_includes_motion_of_the_entrance_pupil():
    fixture = CASES.parent / "rtc" / "geometry" / "iris_break_before_stop_consider.json"
    lens = zmx.parse_text(json.loads(fixture.read_text(encoding="utf-8"))["zmx"])
    system = OpticalSystem(lens, allow_unverified=True)
    k = next(i for i, item in enumerate(system.items) if item.type == "COORDBRK")
    variables = [adtrace.Variable(k, "param", j) for j in (2, 3)]
    values = [v.value(system) for v in variables]
    px, py, hx, hy = [0.21], [-0.43], 0.0, 0.6
    image = system.items[-1].index
    actual = adtrace.trace_ad(system, px, py, variables, values, hx, hy).at(image)["y"].d[:, 0]
    for j, var in enumerate(variables):
        hits = []
        for h in (1e-5, -1e-5):
            changed = copy.deepcopy(lens)
            changed.surface(system.items[k].index).params[var.param] += h
            hit = trace(OpticalSystem(changed, allow_unverified=True), px, py, hx, hy)
            assert not hit.error.any()
            hits.append(hit.y[0, -1])
        assert actual[j] == pytest.approx((hits[0] - hits[1]) / 2e-5, abs=1e-7, rel=1e-6)
