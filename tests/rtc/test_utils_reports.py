"""用原生系统报告、通用图文本、ZOS-API 双精度结果核对线性单位与数字排列。"""

import json
import re
from pathlib import Path

import numpy as np
import pytest

from rtc import lens_data, zmx
from rtc.analysis.report import prescription_data
from rtc.analysis.scan import Axis, LensSource, universal_plot
from rtc.registry import OPERANDS


ROOT = Path(__file__).resolve().parents[1] / "fixtures"
SEQUENTIAL = ("sequential", "iris", "reflective", "folded")
FIRST_ORDER = {"Effective Focal Length": "EFFL", "Image Space F/#": "ISFN", "Working F/#": "WFNO",
               "Entrance Pupil Diameter": "ENPD", "Entrance Pupil Position": "ENPP",
               "Exit Pupil Diameter": "EXPD", "Exit Pupil Position": "EXPP", "Back Focal Length": "BFL",
               "Total Track": "TOTR", "Stop Radius": "stop_radius", "Paraxial Magnification": "PMAG",
               "Paraxial Image Height": "PIMH", "Image Space NA": "ISNA", "Object Space NA": "OBSN",
               "Maximum Radial Field": "maximum_radial_field", "Angular Magnification": "AMAG"}


def _truth(group, case):
    return json.loads((ROOT / "rtc" / "utils" / group / f"{case}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", ("sequential", "iris"))
def test_universal_plot_exported_grid(case):
    lens = zmx.parse(ROOT / "cases" / f"{case}.zmx")
    for scan in _truth("scans", case)["scans"]:
        axes = [Axis(kind, lo, hi, count, surface=surface) for kind, surface, _, lo, hi, count in scan["axes"]]
        op, first, second, data = scan["operand"]
        grid = universal_plot(lens, op, *axes, int1=first, int2=second, data=data)
        native = np.array([list(map(float, r.split())) for r in scan["text"].splitlines() if re.match(r"^\s*[-+.\d]", r)])
        np.testing.assert_array_equal(grid.x, np.linspace(3., 5., 5))
        if scan["analysis"] == "UniversalPlot1D":
            np.testing.assert_allclose(grid.x, native[:, 0])
            native = native[:, 1]
        else:
            np.testing.assert_array_equal(grid.y, np.linspace(65., 35., 4))
        np.testing.assert_allclose(grid.values, native, atol=5.01e-7, rtol=0.)


@pytest.mark.parametrize("case", SEQUENTIAL)
def test_prescription_report_native_numeric_sections(case):
    lens = zmx.parse(ROOT / "cases" / f"{case}.zmx")
    result = prescription_data(lens)
    truth = _truth("reports", case)
    expected = truth["reports"]
    for native, surface in zip(truth["surfaces"], result["surfaces"][1:], strict=True):
        assert native["surface"] == surface["index"]
        np.testing.assert_allclose(surface["vertex"], native["vertex"], rtol=0., atol=1e-9)
        np.testing.assert_allclose(surface["rotation"], native["rotation"], rtol=0., atol=1e-12)
        for name, _, axis, data, value in native["operands"]:
            if name in ("PARY", "PATY"):
                ray = "chief" if data[1] else "marginal"
                assert surface["paraxial"][ray][name] == pytest.approx(value, abs=1e-12)
            if name == "ETVA":
                assert surface["edge_thickness"][1-axis] == pytest.approx(value, abs=1e-12)
    for line in expected["SystemData"].splitlines():
        label, _, val = line.partition(":")
        if name := FIRST_ORDER.get(label.strip()):
            assert result["first_order"][name] == pytest.approx(float(val.split()[0]), rel=5.01e-7, abs=5.01e-7), name
    prescription = expected["PrescriptionDataSettings"]
    cardinal = prescription.split("CARDINAL POINTS:")[1].split("W = ")[1:]
    keys = ["focal_length", "focal_plane", "principal_plane", "anti_principal_plane", "nodal_plane", "anti_nodal_plane"]
    for wave, block in zip(result["cardinal"], cardinal, strict=True):
        for key, line in zip(keys, block.splitlines()[1:7], strict=True):
            values = list(map(float, line.split(":")[1].split()))
            np.testing.assert_allclose(wave[key], values, atol=5.01e-7, rtol=0.)
    fno_section = prescription.split("F/# DATA:\n\n")[1].split("\n \n")[0]
    for row in fno_section.splitlines():
        if re.match(r"^\d+\t", row):
            field, _, *values = row.split("\t")
            pairs = [(p["tangential"], p["sagittal"]) for p in result["f_numbers"] if p["field"] == int(field)]
            np.testing.assert_allclose(np.ravel(pairs), list(map(float, values)), atol=5.01e-5, rtol=0.)
    edge_rows = prescription.split("EDGE THICKNESS DATA:\n\n")[1].split("\n \n")[0].splitlines()[1:]
    for surface, row in zip(result["surfaces"][1:], edge_rows, strict=True):
        columns = list(map(float, row.split()[1:]))
        np.testing.assert_allclose(surface["edge_thickness"], columns * 2 if len(columns) == 1 else columns, atol=5.01e-7, rtol=0.)
    element_rows = [row for row in prescription.splitlines() if row.startswith("Element surf")]
    for element, row in zip(result["elements"], element_rows, strict=True):
        label, vol, density, mass = row.split("\t")
        lo, hi = map(int, re.findall(r"\d+", label))
        assert (element["first"], element["last"]) == (lo, hi)
        np.testing.assert_allclose([element["volume_mm3"] / 1000, element["density_g_cm3"], element["mass_g"]],
                                   [float(vol), float(density), float(mass)], atol=5.01e-7, rtol=0.)
        values = {op: value for op, _, _, _, value in truth["surfaces"][lo - 1]["operands"]}
        assert element["volume_mm3"] == pytest.approx(1000 * values["VOLU"], rel=1e-9)
        assert element["mass_g"] == pytest.approx(values["TMAS"], rel=1e-9)
        assert element["focal_length_mm"] == pytest.approx(values["EFLA"], rel=1e-9)
        assert element["power_per_mm"] == pytest.approx(1 / values["EFLA"], rel=1e-9)


def test_universal_plot_configuration_field_wavelength_merit():
    truth = _truth("scans", "variables")
    lens = zmx.parse_text(truth["zmx"])
    for scan in truth["scans"]:
        kind, number, surface, lo, hi, count = scan["axis"]
        axis = Axis(kind, lo, hi, count, surface=surface, number=number)
        op, i, j, data = scan["operand"]
        actual = universal_plot(lens, op, axis, int1=i, int2=j, data=data)
        expected = np.array([list(map(float, r.split())) for r in scan["text"].splitlines() if re.match(r"^\s*[-+.\d]", r)])
        np.testing.assert_allclose(actual.x, expected[:, 0], atol=1e-12, rtol=0.)
        np.testing.assert_allclose(actual.values, expected[:, 1], atol=0., rtol=5.01e-7, err_msg=str(scan["axis"]))
    assert [lens.thickness(1, c) for c in (1, 2)] == [4., 4.8]
    assert lens.current_config == 1


def test_universal_plot_refuses_unknown_operands_and_coupled_axes():
    lens = zmx.parse_text(_truth("scans", "variables")["zmx"])
    thickness = Axis("thickness", 3., 5., 3, surface=1)
    cell = Axis("configuration_value", 2., 4., 3, surface=1, number=1)
    with pytest.raises(ValueError, match="variables must differ"):
        universal_plot(lens, "STHI", thickness, cell, int1=1)
    with pytest.raises(NotImplementedError, match="unregistered"):
        universal_plot(lens, "ZPLM", thickness)


@pytest.mark.parametrize("case", SEQUENTIAL + ("mixed", "non_sequential"))
def test_native_surface_summary_and_system_settings(case):
    lens = zmx.parse(ROOT / "cases" / f"{case}.zmx")
    actual = prescription_data(lens)
    native = _truth("reports", case)["reports"]["PrescriptionDataSettings"]
    for name, key in (("Temperature (C)", "temperature_c"), ("Pressure (ATM)", "pressure_atm")):
        line = next(line for line in native.splitlines() if line.startswith(name))
        assert actual[key] == float(line.split(":")[1])
    if case == "non_sequential":
        assert actual["surfaces"] == []
        assert actual["first_order"] is None
        assert "SURFACE DATA SUMMARY:" not in native
        return
    if case == "mixed":
        assert actual["first_order"] is None
        group = actual["first_nonsequential_group"]
        assert group == 3 and actual["surfaces"][group+1]["vertex"] is None
        vertices = native.split("GLOBAL VERTEX COORDINATES")[1].split("NSC Object")[0]
        edge = native.split("EDGE THICKNESS DATA:\n\n")[1].split("\n \n")[0].splitlines()[1:]
        for surface in actual["surfaces"][1:group+1]:
            match = re.search(rf"^\s*{surface['index']} \t[^\n]+\n[^\n]+\n[^\n]+", vertices, re.M)
            pose = np.array([list(map(float, line.split("\t")[1:5])) for line in match[0].strip().splitlines()])
            np.testing.assert_allclose(surface["rotation"], pose[:, :3], atol=5e-11)
            np.testing.assert_allclose(surface["vertex"], pose[:, 3], atol=1e-9)
            if surface["index"] < group:
                expected_edge = list(map(float, edge[surface["index"]-1].split()[1:]))
                np.testing.assert_allclose(surface["edge_thickness"], expected_edge, rtol=0., atol=5.01e-7)
        element, = actual["elements"]
        expected = next(line.split("\t")[1:] for line in native.splitlines() if line.startswith("Element surf"))
        np.testing.assert_allclose([element["volume_mm3"]/1000, element["density_g_cm3"], element["mass_g"]],
                                   list(map(float, expected)), rtol=0., atol=5.01e-7)
    table = native.split("SURFACE DATA SUMMARY:\n\n")[1].split("\n \n")[0]
    for row, line in zip(actual["surfaces"], table.splitlines()[1:], strict=True):
        _, typ, radius, thickness, glass, diameter, _, mechanical, conic, *_ = [x.strip() for x in line.split("\t")]
        assert row["type"] == typ
        assert row["glass"] == glass
        for field, text, scale in (("radius", radius, 1), ("conic", conic, 1), ("thickness", thickness, 1),
                                   ("semi_diameter", diameter, 2), ("mech_semi_diameter", mechanical, 2)):
            if text in ("-", ""):
                assert row[field] is None
            else:
                assert scale * row[field] == pytest.approx(float(text), rel=5.01e-7, abs=5.01e-7)


def test_report_volumes_of_non_circular_and_circular_apertures():
    for experiment in _truth("reports", "iris_apertures")["experiments"]:
        lens = zmx.parse_text(experiment["zmx"])
        element = prescription_data(lens)["elements"][-1]
        assert element["volume_mm3"] == pytest.approx(1000 * experiment["volume_cc"], rel=1e-9)
        assert element["mass_g"] == pytest.approx(experiment["mass_g"], rel=1e-9)


@pytest.mark.parametrize("case", SEQUENTIAL + ("mixed", "non_sequential"))
def test_native_mechanical_operands(case):
    data = _truth("reports", "operands")["cases"][case]
    source = LensSource(zmx.parse(ROOT / "cases" / f"{case}.zmx"))
    for op, i, j, target, expected in data["mechanical"]:
        if target:
            clip = min if op == "OMMI" else max
            values = lens_data.mechanical_components(source.lens_view(), op, i, j)
            actual = target + sum(clip(0., value-target) for _, value in values)
        else:
            actual = OPERANDS.evaluate(op, source, i, j, ())
        assert actual == pytest.approx(expected, rel=1e-12, abs=1e-12)
    if case in SEQUENTIAL:
        from rtc_accuracy import assert_reconciled

        first = prescription_data(source.lens_view())["first_order"]
        for op, value in data["pupil"].items():
            assert_reconciled("mm", first[op], value)
            if case == "folded":
                assert first[op] == pytest.approx(value, rel=1e-9)
