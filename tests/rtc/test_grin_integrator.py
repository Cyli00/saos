"""梯度介质两种传播模式的真实光线、体光程和参数切向。"""

import json
from pathlib import Path

import numpy as np
import pytest
from scipy.integrate import solve_ivp

from rtc import grin, zmx
from rtc.grin_integrator import propagate

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "grin"


def _record(name, step):
    record = json.loads((DATA / f"{name}-{step:g}.json").read_text(encoding="utf8"))
    lens = zmx.parse_text(record["zmx"])
    front, back = lens.surface(1), lens.surface(2)
    p = grin.profile(front, lens.active_wavelengths[0][0], DATA)
    return record, p, front.thickness, back.curvature, back.conic


def _reference(p, start, thickness, curvature, conic):
    def medium(x, y, z):
        r2 = x*x+y*y
        n, dr = p[2]+p[3]*r2, p[3]
        dz = 0.
        if p[0] == 3:
            n += p[4]*r2**2+p[5]*r2**3+p[6]*z+p[7]*z*z+p[8]*z**3
            dr += 2*p[4]*r2+3*p[5]*r2**2
            dz = p[6]+2*p[7]*z+3*p[8]*z*z
        return n, np.array((2*x*dr, 2*y*dr, dz))

    def equations(z, state):
        x, y, px, py, pz, _ = state
        n, grad = medium(x, y, z)
        return np.r_[px, py, n*grad, n*n]/pz

    def surface(z, state):
        r2 = state[0]**2+state[1]**2
        return z-thickness-curvature*r2/(1.+np.sqrt(1.-(1.+conic)*curvature**2*r2))

    x, y, z, l, m, n = start
    surface.terminal = True
    index = medium(x, y, z)[0]
    initial = [x, y, index*l, index*m, index*n, 0.]
    result = solve_ivp(equations, (z, thickness+1.), initial, method="DOP853", events=surface,
                       atol=2.e-14, rtol=2.e-13)
    assert result.status == 1
    x, y, px, py, pz, opl = result.y_events[0][0]
    direction = np.array((px, py, pz))
    return np.r_[x, y, result.t_events[0][0], direction/np.linalg.norm(direction), opl]


@pytest.mark.parametrize("name", ["rod", "singlet"])
@pytest.mark.parametrize("step", [.04, .4, .83, 2., 4.])
def test_native_step_and_error_controlled_reference(name, step):
    record, p, thickness, curvature, conic = _record(name, step)
    i = 2
    start = record["trace"]["1"][i][2:8]
    native = propagate(p, *start, thickness, False, curvature, conic)
    hit = record["trace"]["2"][i][2:5]
    expected_opl = record["opth"]["2"][i]-record["opth"]["1"][i]
    np.testing.assert_allclose([native[0], native[1], native[2]-thickness, native[6]],
                               [*hit, expected_opl], rtol=0., atol=1.e-9)
    controlled = propagate(p, *start, thickness, True, curvature, conic)
    np.testing.assert_allclose(controlled, _reference(p, start, thickness, curvature, conic),
                               rtol=0., atol=4.e-11)


@pytest.mark.parametrize("controlled", [False, True])
@pytest.mark.parametrize("variable", ["step", "base_index", "radial", "axial", "thickness", "curvature", "flat_curvature", "conic", "inclination"])
def test_grin_tangent_at_exit(variable, controlled):
    data, p, thickness, curvature, conic = _record("rod", .4) if variable == "flat_curvature" else _record("singlet", .83)
    x, y, z, l, m, _ = data["trace"]["1"][2][2:8]

    def trace(change):
        dtype = np.result_type(change, float)
        coeff = p.astype(dtype)
        state = np.array([x, y, z, l, m, thickness, curvature, conic], dtype=dtype)
        if variable in ("step", "base_index", "radial", "axial"):
            coeff[{"step": 1, "base_index": 2, "radial": 3, "axial": 6}[variable]] += change
        else:
            state[{"thickness": 5, "curvature": 6, "flat_curvature": 6, "conic": 7, "inclination": 3}[variable]] += change
        n = np.sqrt(1.-state[3]**2-state[4]**2)
        return np.asarray(propagate(coeff, *state[:5], n, state[5], controlled, *state[6:]))

    d = 1.e-7 if variable == "flat_curvature" else 1.e-6
    centered = (trace(d)-trace(-d))/(2.*d)
    tangent = trace(1.e-24j).imag*1.e24
    np.testing.assert_allclose(tangent, centered, atol=3.e-8, rtol=1.e-7)


def test_signed_reverse_path_in_uniform_medium():
    _, p, thickness, _, _ = _record("rod", .4)
    p[3] = 0.
    start = (1.3, -1., thickness, .3, -.4, np.sqrt(.75))
    for controlled in (False, True):
        x, y, z, l, m, n, opl = propagate(p, *start, 0., controlled)
        distance = -thickness/start[-1]
        # 原生到平面的最后一步保留有限的轴向残差。
        tol = 5.e-5 if not controlled else 1.e-12
        np.testing.assert_allclose([x, y, z, l, m, n, opl],
                                   [start[0]+distance*l, start[1]+distance*m, 0., *start[3:], p[2]*distance],
                                   rtol=0., atol=tol)


def test_controlled_cartesian_polynomial_agrees_with_same_radial_index():
    data, radial, thickness, curvature, conic = _record("rod", 2.)
    _, polynomial, _, _, _ = _record("cartesian20", .17)
    polynomial[1:64] = 0.
    polynomial[1:4] = (radial[1], 2., radial[2])
    polynomial[7:9] = radial[3]
    start = data["trace"]["1"][2][2:8]
    analytic = propagate(radial, *start, thickness, True, curvature, conic)
    cartesian = propagate(polynomial, *start, thickness, True, curvature, conic)
    np.testing.assert_allclose(cartesian, analytic, atol=2.e-12, rtol=0.)
