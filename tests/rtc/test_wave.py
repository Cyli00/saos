"""回放 OpticStudio 像面波前、Zernike 与成组 OPDX。"""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc_accuracy import assert_reconciled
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
        measured, native = (np.asarray(grid["values"], float) for grid in (actual, grids[0]))
        np.testing.assert_array_equal(np.isfinite(measured), np.isfinite(native))
        assert_reconciled("wave", measured[np.isfinite(native)], native[np.isfinite(native)])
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
        actual = backend.operand(op, n, w, args)
        assert_reconciled("wave", actual, expected)
        assert actual == pytest.approx(expected, abs=1e-7, rel=1e-6)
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


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
@pytest.mark.parametrize("dataset", ["diffraction", "sampling"])
def test_fft_analysis_series_and_images(name, dataset, tmp_path):
    from saos.protocol import SaosError

    backend = RtcBackend(DIRECTORY.parents[1] / "cases" / (name+".zmx"), standalone=True)
    for analysis, options, grids, series, _ in truth(name+"-"+dataset)["analyses"]:
        if analysis not in ("FftPsf", "FftMtf"):
            continue
        if options.get("Type") == "Phase":
            with pytest.raises(SaosError, match="unsupported FFT MTF type Phase"):
                backend.analysis(analysis, options, tmp_path / "phase.txt")
            continue
        out = backend.analysis(analysis, options, tmp_path / "fft.txt")
        if analysis == "FftMtf":
            mine, vendor = out["series"][0], series[0]
            np.testing.assert_allclose(mine["x"], vendor["x"], rtol=1e-10)
            for direction in ("Tangential", "Sagittal"):
                assert_reconciled("fraction", mine["y"][direction], vendor["y"][direction])
                np.testing.assert_allclose(mine["y"][direction], vendor["y"][direction], atol=1e-8, rtol=1e-6)
        elif not grids or not grids[0]["nx"]:
            assert out["status"] == "empty"
        else:
            mine, vendor = out["grids"][0], grids[0]
            for key in ("nx", "ny", "dx", "dy", "min_x", "min_y"):
                assert mine[key] == pytest.approx(vendor[key], rel=1e-10)
            stride = vendor["step"]//mine["step"]
            actual = np.array(mine["values"])[::stride, ::stride]
            assert_reconciled("fraction", actual, vendor["values"])
            np.testing.assert_allclose(actual, vendor["values"], atol=4e-7 if not options["Wavelength"] else 2e-9, rtol=1e-6)


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_fft_operand_grid_and_data(name):
    from saos.protocol import SaosError

    backend = RtcBackend(DIRECTORY.parents[1] / "cases" / (name+".zmx"), standalone=True)
    for op, sample, wave, args, expected in truth(name+"-sampling")["operands"]:
        if not op.startswith("MTF"):
            continue
        if not args[2] or (name == "iris" and sample < 3):
            with pytest.raises(SaosError, match="not reconciled"):
                backend.operand(op, sample, wave, args)
        else:
            actual = backend.operand(op, sample, wave, args)
            assert_reconciled("degree" if args[3] == 3 else "fraction", actual, expected)
            assert actual == pytest.approx(expected, abs=1e-6 if args[3] == 3 else 1e-8)


def test_apodized_fft_and_frequency_without_interpolation():
    from rtc.analysis.diffraction import autocorrelation, fft_image, mtf

    for _, text, analyses in truth("sequential-energy")["apodization"]:
        lens = zmx.parse_text(text)
        system = OpticalSystem(lens, lens.active_wavelengths[0][0], allow_unverified=True)
        for name, _, grids, series in analyses:
            if name == "FftPsf":
                image, spacing = fft_image([(system, 1.)], n=64, output=64, experimental=True)
                assert spacing == pytest.approx(grids[0]["dx"], rel=1e-10)
                np.testing.assert_allclose(image, grids[0]["values"], atol=1e-9, rtol=1e-6)
            else:
                freq = series[0]["x"]
                curves = mtf([(system, 1.)], 0., 0., freq, 64, True, display_top=freq[-1])
                np.testing.assert_allclose(curves["tangential"], series[0]["y"]["Tangential"], atol=1e-9, rtol=1e-6)
    lens = zmx.parse(DIRECTORY.parents[1] / "cases" / "sequential.zmx")
    systems = [(OpticalSystem(lens, wavelength), weight) for wavelength, weight in lens.active_wavelengths]
    exact = autocorrelation(systems, 0., 0., [20.], n=64)["tangential"][0]
    reference = next(t for field, freq, _, t in truth("sequential-codev")["data"] if field == 1 and freq == 20.)
    assert exact == pytest.approx(reference, abs=.0005)
    errors = [abs(mtf(systems, 0., 0., [20.], n, True)["tangential"][0]-exact) for n in (32, 64, 128)]
    assert errors[0] > errors[1] > errors[2]


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_huygens_chief_pixel_and_pupil_convergence(name):
    from rtc.analysis.huygens import planar_image

    lens = zmx.parse(DIRECTORY.parents[1] / "cases" / (name+".zmx"))
    system = OpticalSystem(lens, lens.active_wavelengths[0][0])
    field = [v/scale if scale else 0. for v, scale in zip(lens.fields[2], system._field_scale())]
    errors = []
    for analysis, options, grids, _, _ in truth(name+"-sampling")["analyses"]:
        if analysis != "HuygensPsf" or options["Wavelength"] != 1:
            continue
        pupil = int(options["PupilSampleSize"].split("_")[1].split("x")[0])
        image = planar_image(system, *field, pupil=pupil, pixels=32, delta=1., cell_width=(0., 0.))
        expected = np.array(grids[0]["values"])
        assert image[16, 16] == pytest.approx(expected[16, 16], abs=1e-9)
        errors.append(np.max(abs(image-expected)))
    assert errors[0] > errors[1] > errors[2]


def test_fraction_and_inverse_resolve_partial_pixels():
    from rtc.analysis.encircled import ImageEnergy

    image = ImageEnergy([[1.]], 2., (0., 0.))
    for kind, fraction in (("encircled", np.pi/16), ("ensquared", .25), ("x", .5), ("y", .5)):
        assert image.fraction(.5, kind) == pytest.approx(fraction)
        assert image.distance(fraction, kind) == pytest.approx(.5)
    shifted = ImageEnergy([[0., 2., 0.], [3., 0., 0.]], 1., (1., 0.))
    assert shifted.fraction(.5, "ensquared") == pytest.approx(.4)
    assert shifted.fraction(1e15) == 1.


@pytest.mark.parametrize("name", ["sequential", "iris", "reflective"])
def test_huygens_psf_mtf_and_strehl(name, tmp_path):
    backend = RtcBackend(DIRECTORY.parents[1] / "cases" / (name+".zmx"), standalone=True)
    for analysis, options, grids, series, _ in truth(name+"-diffraction")["analyses"]:
        if analysis == "HuygensPsf":
            session = backend.huygens(options["Wavelength"], 32, 32)
            try:
                values, dx, dy = session.psf(options["Field"], 1.)
                assert dx == dy == grids[0]["dx"]
                assert_reconciled("fraction", values, grids[0]["values"])
                np.testing.assert_allclose(values, grids[0]["values"], rtol=1e-6, atol=1e-9)
            finally:
                session.close()
        elif analysis == "HuygensMtf":
            out = backend.analysis(analysis, options, tmp_path / "mtf.txt")
            for direction in ("Tangential", "Sagittal"):
                np.testing.assert_allclose(out["series"][0]["x"], series[0]["x"], rtol=1e-10)
                assert_reconciled("fraction", out["series"][0]["y"][direction], series[0]["y"][direction])
                np.testing.assert_allclose(out["series"][0]["y"][direction], series[0]["y"][direction], rtol=1e-6, atol=2e-9)
    for op, n, w, args, expected in truth(name+"-energy-sampling")["operands"]:
        if op == "STRH":
            assert backend.operand(op, n, w, args) == pytest.approx(expected, abs=2e-9, rel=1e-6)


@pytest.mark.parametrize("name", ["folded", "sequential_reverse"])
def test_posed_analysis_replay(name, tmp_path):
    from saos.protocol import ErrorCode, SaosError

    data = truth(name+"-posed")
    path = tmp_path / "posed.zmx"
    path.write_text(data["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    for analysis, options, recorded in data["analyses"]:
        if analysis == "FftPsf" and not recorded["grids"][0]["nx"]:
            with pytest.raises(SaosError, match="tilted or decentred") as exc:
                backend.analysis(analysis, options, path.with_suffix(".txt"))
            assert exc.value.code == ErrorCode.BACKEND_UNSUPPORTED
            continue
        result = backend.analysis(analysis, options, path.with_suffix(".txt"))
        measured = backend.provenance()["operands_unverified"]
        if analysis in {"FftMtf", "FftPsf", "HuygensPsf", "HuygensMtf"}:
            assert not measured
        if analysis in KINDS:
            coefficients = [float(v) for v in re.findall(r"(?m)^Z\s+\d+\s+(\S+)", recorded["text"])]
            np.testing.assert_allclose(result["coefficients"], coefficients, rtol=1e-6, atol=1e-8)
            stats = result["rays"]
            for line in recorded["text"].splitlines():
                if line.startswith("From integration of the fitted"):
                    stats = result.get("fitted", {})
                label, _, value = line.partition(":")
                if label.strip() in stats:
                    assert stats[label.strip()] == pytest.approx(float(value.split()[0]), abs=1e-7, rel=1e-6)
        elif analysis in ("FftMtf", "HuygensMtf"):
            curve, expected = result["series"][0], recorded["series"][0]
            np.testing.assert_allclose(curve["x"], expected["x"], atol=1e-12, rtol=1e-12)
            for axis, values in expected["y"].items():
                np.testing.assert_allclose(curve["y"][axis], values, rtol=1e-6, atol=2e-9 if analysis == "HuygensMtf" else 1e-10)
        else:
            grid, expected = result["grids"][0], recorded["grids"][0]
            assert grid["dx"] == pytest.approx(expected["dx"], rel=1e-9)
            assert grid["dy"] == pytest.approx(expected["dy"], rel=1e-9)
            np.testing.assert_allclose(np.asarray(grid["values"], float), np.asarray(expected["values"], float),
                                       rtol=1e-6, atol=1e-9 if analysis == "WavefrontMap" else 0)


def test_strehl_on_aimed_posed_and_apodized_pupils(tmp_path):
    from saos.protocol import ErrorCode, SaosError

    fixtures = DIRECTORY.parent
    data = json.loads((fixtures / "gaps" / "strehl.json").read_bytes())
    for name, rows in data.items():
        path = fixtures.parent / "cases" / f"{name}.zmx"
        if not path.exists():
            directory = {"iris_real": "wave", "gaussian": "modes", "sequential_reverse": "geometry"}[name]
            raw = json.loads((fixtures / directory / f"{name}.json").read_bytes())["zmx"]
            path = tmp_path / f"{name}.zmx"
            path.write_text(raw, encoding="utf-16")
        backend = RtcBackend(path, standalone=True)
        assert backend.unreconciled(["STRH"]) == []
        for sampling, wave, field, expected in rows:
            if name == "gaussian" and sampling == 2 and wave == 0:
                with pytest.raises(SaosError, match="spherical Huygens") as caught:
                    backend.operand("STRH", sampling, wave, [field])
                assert caught.value.code == ErrorCode.BACKEND_UNSUPPORTED
            else:
                assert_reconciled("fraction", backend.operand("STRH", sampling, wave, [field]), expected)


@pytest.mark.parametrize("name,wave,grid_exists", [
    ("iris_ellipse", 2, False), ("iris_ellipse", 3, False),
    ("iris_semi_2", 1, False), ("sequential_fno", 0, True),
])
def test_fft_grid_availability_counterexamples_keep_the_sampling_flag(name, wave, grid_exists, tmp_path):
    path = tmp_path / "sampling.zmx"
    path.write_text(truth(name)["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    options, native = next((o, g) for analysis, o, g, _, _ in truth(name + "-diffraction")["analyses"]
                           if analysis == "FftPsf" and o["Wavelength"] == wave and o["Field"] == 2)
    assert bool(native and native[0]["nx"]) != grid_exists
    result = backend.analysis("FftPsf", options, path.with_suffix(".txt"))
    assert bool(result["grids"]) == grid_exists
    assert any("FftPsf" in reason for reason in backend.provenance()["operands_unverified"])


@pytest.mark.parametrize("name", ["iris_real", "iris_spider", "iris_spider_decentred", "reflective_biconic"])
def test_wavefront_rms_stress_against_native_merit_rows(name, tmp_path):
    record = truth(name)
    path = tmp_path / "wave.zmx"
    path.write_text(record["zmx"], encoding="utf-16")
    backend = RtcBackend(path, standalone=True)
    failures = 0
    for op, n, wave, args, expected in record["rms"]:
        actual = backend.operand(op, n, wave, args)
        if op == "RWRE" and "spider" in name and n == 2 and args == [0., 1.]:
            with pytest.raises(AssertionError, match="wave"):
                assert_reconciled("wave", actual, expected)
            failures += 1
        else:
            assert_reconciled("wave", actual, expected)
        assert bool(backend.unreconciled([op])) == (op == "RWRE" or name == "iris_real")
    assert failures == (4 if "spider" in name else 0)
