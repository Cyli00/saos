"""环境修正后 GRIN 入射、体内传播、出口与近轴折射的真机分段回放。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import adtrace, firstorder, zmx
from rtc.analysis.cardinal import paraxial_ray
from rtc.material import Environment, GlassCatalog
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend import rtc_lens
from saos.backend.rtc import RtcBackend


DATA = Path(__file__).parents[1] / "fixtures" / "rtc" / "grin"


@pytest.mark.parametrize("stem", ["rod-0.4", "tilted_gk-0.17", "gradium-0.17"])
def test_global_and_local_grin_environment(stem, tmp_path):
    probe = json.loads((DATA / "probes" / f"{stem}-environment.json").read_bytes())
    original = json.loads((DATA / f"{stem}.json").read_bytes())["zmx"]
    rays = np.asarray(probe["rays"])
    path = tmp_path / "thermal.zmx"
    for reference in [*probe["global"], probe["local"]]:
        lens = zmx.parse_text(reference.get("zmx", original))
        if "environment" in reference:
            lens.environment = Environment(*reference["environment"])
        rtc_lens.write(lens, path)
        backend = RtcBackend(path, standalone=True, glass_dir=DATA / "catalog")
        wavelengths = [w for w, _ in lens.active_wavelengths]
        np.testing.assert_allclose(backend.medium_indices(1, wavelengths), reference["INDX"], atol=1e-9, rtol=0.)
        for wave, w in enumerate(wavelengths, 1):
            system = OpticalSystem(backend.lens, w, glasses=backend.glasses)
            assert backend.operand("I1VA", 1, wave, []) == pytest.approx(reference["I1VA"][wave-1], abs=1e-9, rel=0.)
            assert firstorder.effl(system) == pytest.approx(reference["EFFL"][wave-1], abs=1e-9, rel=0.)
            ix = np.flatnonzero(rays[:, 0] == wave)
            _, hx, hy, px, py = rays[ix].T
            block = trace(system, px, py, hx, hy)
            for i in ix:
                para = paraxial_ray(system, 4, *rays[i, 1:])
                np.testing.assert_allclose([para[k] for k in ("PARX", "PARY", "PATX", "PATY")],
                                           reference["paraxial"][i], atol=1e-9, rtol=0.)
            for surface in (1, 2, 4):
                key = str(surface)
                real = block.at(surface)
                actual = np.column_stack([real[k] for k in ("x", "y", "z", "l", "m", "n")])
                measured = np.asarray(reference["trace"][key])[ix]
                np.testing.assert_array_equal(block.error, measured[:, 0])
                np.testing.assert_allclose(actual, measured[:, 2:], atol=1e-9, rtol=0.)
                opl = np.asarray(reference["opth"][key])-np.asarray(reference["opth"]["1"])
                np.testing.assert_allclose(real["opl"]-block.opl[:, 0], opl[ix], atol=1e-9, rtol=0.)


def test_ray_tangent_with_a_local_grin_environment():
    probe = json.loads((DATA / "probes" / "rod-0.4-environment.json").read_bytes())
    lens = zmx.parse_text(probe["local"]["zmx"])
    system = OpticalSystem(lens, glasses=GlassCatalog(DATA / "catalog"))
    variables = [adtrace.Variable(0, "param", 2)]
    theta = np.array([variables[0].value(system)])
    pupil = [.27, -.61], [.38, -.43]
    ad = adtrace.trace_ad(system, *pupil, variables, theta, .21, -.37).at(4)
    delta = 1e-5
    terms = [trace(adtrace.system_with_variables(system, variables, theta+change), *pupil, .21, -.37).at(4)
             for change in (delta, -delta)]
    for key in ("x", "y", "l", "m", "opl"):
        np.testing.assert_allclose(ad[key].d[0], (terms[0][key]-terms[1][key])/(2.*delta), atol=2e-8, rtol=0.)
