"""回放几何能量窗口及方格几何 MTF 的真机采样。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.energy import geometric_encircled_energy, geometric_mtf_curve, geometric_mtf_vs_field
from saos.backend.rtc import RtcBackend


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CASES = ("sequential", "iris", "reflective", "sequential_weights", "sequential_x",
         "iris_vignetting", "iris_no_apertures", "reflective_no_obscuration")


@pytest.fixture(params=CASES)
def energy_data(request, tmp_path):
    name = request.param
    folder = FIXTURES / "rtc" / "rays"
    original = json.loads((folder / f"{name}.json").read_text(encoding="utf8"))
    if "zmx" in original:
        path = tmp_path / f"{name}.zmx"
        path.write_text(original["zmx"], encoding="utf8")
    else:
        path = FIXTURES / "cases" / f"{name}.zmx"
    return path, json.loads((folder / f"{name}_energy.json").read_text(encoding="utf8"))


def test_energy_curves(energy_data):
    path, data = energy_data
    lens = zmx.parse(path)
    shapes = {"Encircled": "encircled", "X_Only": "x", "Y_Only": "y", "Ensquared": "ensquared"}
    references = {"ChiefRay": "chief", "Vertex": "vertex", "Centroid": "centroid"}
    for record in data["analyses"]:
        if record["analysis"] != "GeometricEncircledEnergy":
            continue
        opt = record["options"]
        wave = opt.get("Wavelength", 0)
        experimental = opt.get("ShowDiffractionLimit", True) and (bool(wave) or len({wt for _, wt in lens.active_wavelengths}) > 1)
        axis, curves = geometric_encircled_energy(
            lens, wave=wave, sample_size=32 if "SampleSize" in opt else 64,
            shape=shapes[opt.get("Type", "Encircled")], reference=references[opt.get("ReferTo", "Centroid")],
            max_radius_um=opt.get("RadiusMaximum", 0.), diffraction_limit=opt.get("ShowDiffractionLimit", True),
            experimental=experimental,
        )
        for i, series in enumerate(record["series"], 1):
            np.testing.assert_allclose(axis, series["x"], rtol=1e-14, atol=1e-14)
            truth = np.array(series["y"]["Fraction"])
            if experimental:
                small = truth < 1e-4
                np.testing.assert_allclose(curves[i][small], truth[small], atol=2e-10, rtol=1e-6)
                np.testing.assert_allclose(curves[i][~small], truth[~small], atol=2e-15, rtol=1e-6)
            else:
                np.testing.assert_allclose(curves[i], truth, atol=2e-15, rtol=1e-6)


def test_mtf_rectangular_operands(energy_data):
    path, data = energy_data
    backend = RtcBackend(path, standalone=True)
    for name, samp, wave, args, value in data["operands"]:
        if name not in ("GMTS", "GMTT", "GMTA"):
            continue
        assert backend.operand(name, samp, wave, args) == pytest.approx(value, rel=1e-6, abs=1e-12)


def test_mtf_series(energy_data):
    path, data = energy_data
    lens = zmx.parse(path)
    for record in data["analyses"]:
        name, opt = record["analysis"], record["options"]
        if name == "GeometricEncircledEnergy":
            continue
        common = dict(wave=opt.get("Wavelength", 0), sample_size=32 if "SampleSize" in opt else 64,
                      diffraction_limit=opt.get("MultiplyByDiffractionLimit", True))
        if name == "GeometricMtf":
            maximum = opt.get("MaximumFrequency", 0.)
            axis, curves = geometric_mtf_curve(lens, max_frequency=maximum, **common)
        else:
            axis, curves = geometric_mtf_vs_field(lens, field_density=opt.get("FieldDensity", 10), **common)
        for curve, series in zip(curves.values(), record["series"], strict=True):
            np.testing.assert_allclose(axis, series["x"], atol=2e-14, rtol=1e-14)
            np.testing.assert_allclose(curve, [series["y"]["Sagittal"], series["y"]["Tangential"]],
                                       atol=5e-13, rtol=1e-6)


def test_geometric_energy_operands(energy_data):
    from saos.protocol import SaosError

    path, data = energy_data
    backend = RtcBackend(path, standalone=True)
    for name, samp, wave, args, value in data["operands"]:
        if name not in ("GENC", "GENF"):
            continue
        if path.stem.startswith("sequential") and args[0] == 1 and args[3] != 2:
            with pytest.raises(SaosError, match="sub-Airy"):
                backend.operand(name, samp, wave, args)
        else:
            assert backend.operand(name, samp, wave, args) == pytest.approx(value, rel=1e-6, abs=1e-12)


def test_diffraction_scaled_energy_at_native_physical_radii():
    from rtc_accuracy import assert_reconciled

    fixtures = FIXTURES / "rtc"
    data = json.loads((fixtures / "gaps" / "geometric-energy-radii.json").read_bytes())
    for name, rows in data.items():
        reference = json.loads((fixtures / "rays" / f"{name}.json").read_bytes())
        lens = zmx.parse_text(reference["zmx"]) if "zmx" in reference else zmx.parse(FIXTURES / "cases" / f"{name}.zmx")
        for sampling, wave, field, radius, expected in rows:
            axis, curves = geometric_encircled_energy(lens, field=field, wave=wave, sample_size=sampling,
                                                     max_radius_um=radius)
            assert_reconciled("um", axis[1] * 396, radius)
            assert_reconciled("fraction", np.r_[curves[field][:8], curves[field][8::8]], expected)
