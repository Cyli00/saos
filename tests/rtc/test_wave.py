"""回放 OpticStudio 像面波前、Zernike 与成组 OPDX。"""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis import zernike
from rtc.analysis.wave_export import KINDS
from rtc.system import OpticalSystem
from saos.backend.rtc import RtcBackend

DIRECTORY = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "wave"
CASES = ["sequential", "iris", "reflective", "reflective_one_mirror", "reflective_no_obscuration"]


def truth(name):
    return json.loads((DIRECTORY / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("name", CASES)
def test_wavefront_coefficients_and_integrals(name):
    data = truth(name)
    lens = zmx.parse_text(data["zmx"])
    for analysis, options, listing in data["analysis"] + data["options"]:
        if analysis not in KINDS:
            continue
        kind = KINDS[analysis]
        system = OpticalSystem(lens, lens.active_wavelengths[options["Wavelength"] - 1][0])
        h = [v/s if s else 0. for v, s in zip(lens.fields[options["Field"] - 1], system._field_scale())]
        n = int(options.get("SampleSize", "S_64x64")[2:].split("x")[0])
        terms = options.get("MaximumNumberOfTerms", 10 if kind == "annular" else 37)
        kwargs = dict(kind=kind, size=n, terms=terms, epsilon=.5 if kind == "annular" else 0.,
                      vertex=options.get("ReferenceOBDToVertex", False), experimental=True)
        if name == "iris" and terms == 231 and n == 32:
            with pytest.raises(NotImplementedError, match="ill-conditioned"):
                zernike.fit(system, *h, **kwargs)
            continue
        result = zernike.fit(system, *h, **kwargs)
        coeff = [float(v) for v in re.findall(r"(?m)^Z\s+\d+\s+(\S+)", listing)]
        assert result.coefficients == pytest.approx(coeff, abs=1e-6, rel=1e-6)
        source = result.rays
        for line in listing.splitlines():
            if line.startswith("From integration of the fitted"):
                source = result.fitted
            label, _, value = line.partition(":")
            idx = {"RMS (to chief)": -5, "RMS (to centroid)": -4, "Variance": -3, "Strehl Ratio (Est)": -2,
                   "Peak to Valley (to chief)": -7, "Peak to Valley (to centroid)": -8,
                   "RMS fit error": -1, "Maximum fit error": 0}.get(label.strip())
            if idx is not None:
                assert (source if idx in source else result.rays)[idx] == pytest.approx(float(value.split()[0]), abs=1e-6, rel=1e-6)


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_backend_wavefront_grid_and_mask(name, tmp_path):
    data = truth(name)
    path = tmp_path / "lens.zmx"
    path.write_text(data["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for options, grids in data["maps"]:
        actual = backend.analysis("WavefrontMap", options, tmp_path / "map.txt")["grids"][0]
        for key in ("nx", "ny", "dx", "dy", "min_x", "min_y"):
            assert actual[key] == grids[0][key]
        np.testing.assert_allclose(np.array(actual["values"], float), np.array(grids[0]["values"], float), rtol=0, atol=1e-6)


def test_grouped_opdx_values_and_merit(tmp_path):
    for group in truth("sequential")["opdx"]:
        path = tmp_path / "merit.zmx"
        path.write_text(group["zmx"], encoding="utf-16")
        backend = RtcBackend(path, standalone=True)
        mine = [row for row in backend.merit_rows() if row["type"] == "OPDX"]
        assert [r["row"] for r in mine] == [r["row"] for r in group["rows"]]
        assert [r["value"] for r in mine] == pytest.approx([r["value"] for r in group["rows"]], abs=1e-8)
        expected = np.average([r["value"]**2 for r in group["rows"]], weights=[r["weight"] for r in group["rows"]])
        assert backend.merit_value() == pytest.approx(np.sqrt(expected), abs=1e-9)


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_registered_wave_operands_and_field_scan(name, tmp_path):
    data = truth(name)
    path = tmp_path / "lens.zmx"
    path.write_text(data["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for op, n, w, args, expected in data["rms"]:
        assert backend.operand(op, n, w, args) == pytest.approx(expected, abs=1e-7, rel=1e-6)
    for op, term, w, args, expected in data["operands"]:
        if args[1] == len(backend.lens.fields) and w == 1:
            assert backend.operand(op, term, w, args) == pytest.approx(expected, abs=1e-7, rel=1e-6)
    for op, options, table in data["options"][-3:]:
        out = backend.analysis(op, options, tmp_path / "vs-field.txt")
        series = out["series"][0]
        rows = np.array([[float(v) for v in line.split()] for line in table.splitlines()[1:] if line.strip()])
        np.testing.assert_allclose(np.column_stack([series["x"], *series["y"].values()]), rows, rtol=5e-5, atol=1e-7)


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_contiguous_zernike_merit_rows(name, tmp_path):
    data = truth(name+"-zernike-rows")
    path = tmp_path / "merit.zmx"
    path.write_text(data["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    actual = [row["value"] for row in backend.merit_rows() if row["type"] == "ZERN"]
    expected = [row["value"] for row in data["rows"] if row["type"] == "ZERN"]
    np.testing.assert_allclose(actual, expected, atol=1e-7, rtol=1e-6)


def test_fraction_and_inverse_resolve_partial_pixels():
    from rtc.analysis.encircled import ImageEnergy

    image = ImageEnergy([[1.]], 2., (0., 0.))
    for kind, fraction in (("encircled", np.pi/16), ("ensquared", .25), ("x", .5), ("y", .5)):
        assert image.fraction(.5, kind) == pytest.approx(fraction)
        assert image.distance(fraction, kind) == pytest.approx(.5)
    shifted = ImageEnergy([[0., 2., 0.], [3., 0., 0.]], 1., (1., 0.))
    assert shifted.fraction(.5, "ensquared") == pytest.approx(.4)
    assert shifted.fraction(1e15) == 1.
