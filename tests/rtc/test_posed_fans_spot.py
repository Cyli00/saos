"""回放坐标断点及面倾斜偏心处方的像差扇图和点列。"""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from rtc import zmx
from rtc.analysis.fans import ray_fans
from rtc.analysis.spot import standard_spot


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
KINDS = {"RayFan": "transverse", "OpticalPathFan": "opd", "PupilAberrationFan": "pupil"}


@pytest.fixture(scope="module", params=["folded", "sequential_explicit"])
def posed(request):
    case = request.param
    data = json.loads((FIXTURES / "rtc" / "rays" / f"{case}_posed.json").read_text(encoding="utf-8"))
    if case == "folded":
        lens = zmx.parse(FIXTURES / "cases" / f"{case}.zmx")
    else:
        geometry = json.loads((FIXTURES / "rtc" / "geometry" / f"{case}.json").read_text(encoding="utf-8"))
        lens = zmx.parse_text(geometry["zmx"])
    return lens, data


@pytest.mark.parametrize("name", tuple(KINDS))
def test_posed_fan_series(posed, name):
    lens, data = posed
    wavelength = {f"{um:.6f}": i for i, (um, _) in enumerate(lens.active_wavelengths, 1)}
    for chart in (a for a in data["analyses"] if a["analysis"] == name):
        o = chart["options"]
        settings = dict(wave=o.get("Wavelength", 0), field=o.get("Field", 0),
                        rays=o.get("NumberOfRays", 20), surface=o.get("Surface"),
                        check_apertures=o.get("CheckApertures", True),
                        tangential=o.get("Tangential", "Y")[-1].lower(), sagittal=o.get("Sagittal", "X")[-1].lower())
        if data["case"] == "folded" and o.get("Surface") in (1, 3):
            assert chart["series"]
            with pytest.raises(NotImplementedError, match="afocal reference plane"):
                ray_fans(lens, KINDS[name], **settings)
            continue
        curves = ray_fans(lens, KINDS[name], **settings)
        actual = {(f.field, f.direction, f.wave): f for f in curves}
        for i, series in enumerate(chart["series"]):
            for band, samples in series["y"].items():
                if band == "None":
                    continue
                curve = actual.pop((o.get("Field", i//2+1), ("tangential", "sagittal")[i%2], wavelength[band]))
                np.testing.assert_allclose(curve.pupil, series["x"], atol=1e-14, rtol=0)
                tolerance = 1e-9 if name == "PupilAberrationFan" else 1e-6
                np.testing.assert_allclose(curve.values, np.asarray(samples, dtype=float), atol=tolerance, rtol=0)
        assert not actual


def test_posed_standard_spot(posed):
    lens, data = posed
    for chart in (a for a in data["analyses"] if a["analysis"] == "StandardSpot"):
        o = chart["options"]
        spots = standard_spot(lens, wave=o.get("Wavelength", 0), density=o.get("RayDensity", 6),
                              pattern=o.get("Pattern", "Hexapolar").lower(), reference=o.get("ReferTo", "Chief").lower(),
                              airy=o.get("ShowAiryDisk", False))
        references = np.asarray(re.findall(r"Image coordinate\s*:\s*(\S+)\s+(\S+)", chart["text"]), dtype=float)
        sizes = np.asarray(re.findall(r"RMS Spot [XY] Size\s*:\s*(\S+)", chart["text"]), dtype=float).reshape(-1, 2)
        for s in spots:
            row = s.field-1
            truth = [chart["spot"][metric][row][0] for metric in ("rms_radius", "geo_radius")]
            np.testing.assert_allclose(1000*np.asarray([s.rms, s.geo]), truth, atol=1e-9, rtol=1e-6)
            np.testing.assert_allclose(s.reference, references[row], atol=1e-12, rtol=5e-9)
            np.testing.assert_allclose(1000 * np.sqrt(np.mean((s.intercepts - s.reference)**2, axis=0)),
                                       sizes[row], atol=1e-9, rtol=1e-6)


def test_posed_spot_airy_radii(posed):
    lens, data = posed
    numbers = {(kind, field, wave): value for kind, field, wave, _, value in data["operands"]}
    for wave, (um, _) in enumerate(lens.active_wavelengths, 1):
        for spot in standard_spot(lens, wave=wave, airy=True):
            radii = [1.22e-3 * um * numbers[kind, spot.field, wave] for kind in ("SFNO", "TFNO")]
            np.testing.assert_allclose(spot.airy, radii, atol=0, rtol=1e-9)
