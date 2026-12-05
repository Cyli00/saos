"""Grid Sag 的 OpticStudio 近轴传递与光瞳切向。"""

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, dual, firstorder, geometry, zmx
from rtc.grid_data import GridData
from rtc.system import OpticalSystem
from rtc.trace import trace

DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "surfaces2" / "GRID_SAG.json"


@pytest.mark.parametrize("curvature,params,semi,focal", [
    (0., {}, 5., 604.8598491017138),
    (1/61.5, {}, 5.017930932771451, 100.32230759349575),
    (1/61.5, {2: -3e-5}, 5.016257106981771, 100.32232313347393),
    (1/61.5, {1: 7e-4}, 5.0194850623703635, 93.60000945748477),
])
def test_grid_without_imported_data_paraxial_focal_length(curvature, params, semi, focal):
    lens = zmx.parse_text(json.loads(DATA.read_text(encoding="utf-8"))["zmx"])
    surface = lens.surface(1)
    surface.grid = None
    surface.curvature, surface.conic, surface.semi_diameter = curvature, -.3, semi
    surface.params = params
    assert firstorder.effl(OpticalSystem(lens)) == pytest.approx(focal, rel=1e-9)


def test_shifted_grid_knot_paraxial_curvature_and_aperture_tangent():
    surface = zmx.Surface(1, "GRID_SAG", semi_diameter=8., params={0: 1.})
    edge = .00800025
    y = edge + (2-np.arange(5))*2.4
    nodes = np.zeros((5, 7, 5))
    nodes[:, :, 0] = .5*np.maximum(0., y[:, None]-edge)
    nodes[:, :, 2] = .5*(y[:, None] > edge)
    surface.grid = GridData(7, 5, 1.6, 2.4, 0., edge, nodes)
    shape = geometry.GridSag(surface, [("semi_diameter", 0, dual.Dual.param(8., 0, 1))])
    curvature = shape.vertex_curvature("y")
    assert curvature.v == pytest.approx(11.617524837481161, rel=1e-9)
    step = 1e-6
    plus, minus = (geometry.make(replace(surface, semi_diameter=8.+sign*step)).vertex_curvature("y")
                   for sign in (1, -1))
    assert curvature.d[0] == pytest.approx((plus-minus)/(2*step), rel=5e-8)


def test_grid_node_moves_the_entrance_pupil_of_a_downstream_stop():
    lens = zmx.parse_text(json.loads(DATA.read_text(encoding="utf-8"))["zmx"])
    lens.surface(1).is_stop = False
    lens.surface(2).is_stop = True
    system = OpticalSystem(lens)
    variable = adtrace.Variable(0, "grid", 9)
    theta = np.array([variable.value(system)])
    px, py, hx, hy = [.15, -.55], [.22, -.25], .5, .5
    image = system.items[-1].index
    derivative = adtrace.trace_ad(system, px, py, [variable], theta, hx, hy).at(image)["x"].d[0]
    step = 1e-4
    plus, minus = (trace(adtrace.system_with_variables(system, [variable], theta+sign*step),
                         px, py, hx, hy).at(image)["x"] for sign in (1, -1))
    np.testing.assert_allclose(derivative, (plus-minus)/(2*step), rtol=1e-5, atol=2e-9)
