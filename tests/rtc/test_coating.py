"""逐列回放 OpticStudio 镀膜角度与波长扫描。"""

import json
from pathlib import Path

import numpy as np
import pytest

from rtc.coating import CoatingFile
from rtc.system import OpticalSystem
from rtc.zmx import parse_text

POLAR = Path(__file__).resolve().parents[1] / "fixtures" / "rtc" / "polar"


@pytest.mark.parametrize("name", ["stack", "table"])
def test_coating_analysis_curves(name):
    data = json.loads((POLAR / f"{name}.json").read_text(encoding="utf-8"))
    file = CoatingFile.parse(data["coating_text"])
    lens = parse_text(data["zmx"])
    primary = lens.wavelengths[lens.primary_wave - 1][0]
    for analysis in data["coating_analyses"]:
        settings = analysis["settings"]
        surface = settings["Surface"]
        for series in analysis["series"]:
            for j, x in enumerate(series["x"]):
                if j and x == 0.:
                    continue
                angle = settings.get("Angle", x)
                wavelength = x if "Angle" in settings else float(analysis["report_header"][-1].split()[-1])
                system = OpticalSystem(lens, wavelength)
                n1, n2 = abs(system.n_before(surface - 1)), abs(system.items[surface - 1].n_after)
                coefficients = file.coefficients(lens.surface(surface).coating, wavelength, primary, n1, n2, angle, reverse=n2 == 1. and n1 != 1.)
                for key, actual in coefficients.curves().items():
                    expected = series["y"][key][j]
                    if "Phase" in key or "Retard" in key:
                        assert abs((actual - expected + 180) % 360 - 180) < 1e-8
                    else:
                        assert actual == pytest.approx(expected, rel=1e-9, abs=1e-14)


def test_coating_catalog_limits_and_opaque_layers():
    rows = [f"{i + 1} {1.4 if i != 119 else 1.8} 0" for i in range(121)]
    file = CoatingFile.parse("MATE GLASS\n" + "\n".join(rows) + "\nMATE METAL\n1 2 -5\nCOAT BLOCK\nMETAL 1000 1\nENCRYPTED PRIVATE")
    assert file.index("glass", 120) == pytest.approx(1.4)
    c = file.coefficients("BLOCK", .5, .5, 1., 1.5, 0.)
    assert c.ts == 0.
    assert c.rs == pytest.approx((1. - (2 - 5j)) / (1. + (2 - 5j)))
    with pytest.raises(NotImplementedError, match="encrypted"):
        file.coefficients("PRIVATE", .5, .5, 1., 1.5, 0.)


def test_coated_singlet_codev_cross_check():
    file = CoatingFile.parse("MATE FILM\n.5876 1.379999995231628 0\nCOAT QW\nFILM .25")
    glass = 1.499998055246266
    front = file.coefficients("QW", .5876, .5876, 1., glass, 0.)
    back = file.coefficients("", .5876, .5876, glass, 1., 0.)
    assert abs(front.ts * back.ts) ** 2 == pytest.approx(.9464540601344266, abs=1e-15, rel=0.)


@pytest.mark.parametrize("text", ["COAT A\nU 1", "TABLE A\nWAVE .5 1 1 0 0", "MATE G\n1 nan 0",
                                  "MATE G\n1 1.4 0\nCOAT A\nG 1 0 2"])
def test_malformed_coating_rejected(text):
    with pytest.raises(ValueError):
        CoatingFile.parse(text)
