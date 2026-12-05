"""从公开 ZOS-API 录制镀膜、逐面偏振与系统透过率真值。"""

from __future__ import annotations

import json
import re
import tempfile
from math import fsum
from pathlib import Path

from rtc import zmx
from saos import fast, prescription

ROOT = Path(__file__).parent / "fixtures"
TARGET = ROOT / "rtc" / "polar"
COATING = """MATE WPLOW
0.4861 1.42 0
0.5876 1.39 0
0.6563 1.37 0
MATE WPHIGH
0.4861 2.1 -0.08
0.5876 2.02 -0.06
0.6563 1.99 -0.04
TAPR WPQUAD
RT 0 0.75
RT 2 0.025
COAT WPSTACK
WPLOW 0.22 0 2
WPHIGH 0.04 1 2
COAT WPTAPER
WPLOW 0.25 0 0 WPQUAD
COAT WPBACK1
WPHIGH 0.05 1
COAT WPBACK2
WPHIGH 0.15 1
COAT WPTWO
WPLOW 0.22
WPHIGH 0.04 1
COAT WPTWOB
WPLOW 0.22
WPHIGH 0.14 1
COAT WPFOUR
WPLOW 0.22
WPHIGH 0.04 1
WPLOW 0.22
WPHIGH 0.04 1
COAT WPFOURB
WPLOW 0.22
WPHIGH 0.04 1
WPLOW 0.22
WPHIGH 0.14 1
COAT WPLOOPB
WPLOW 0.22 0 2
WPHIGH 0.14 1 2
COAT I.75
IDEAL WPSPLIT 0.6 0.2
IDEAL2 WPIDEAL 0.2 0.1 0.7 -0.2 -0.1 0.35 0.55 0.1 0
TABLE WPTABLE
ANGL 0
WAVE 0.4861 0.1 0.1 0.8 0.8 20 20 -15 -15
WAVE 0.6563 0.2 0.2 0.6 0.6 25 25 30 30
ANGL 45
WAVE 0.4861 0.2 0.05 0.65 0.85 50 10 -40 5
WAVE 0.6563 0.3 0.08 0.55 0.8 55 15 25 -5
"""
EVANESCENT = """MATE WPGAP
0.5876 0.5 0
MATE WPEND
0.5876 1.7 0
COAT WPEVA
WPGAP 0.05 1
WPEND 0.02 1
COAT WPEVB
WPGAP 0.1 1
WPEND 0.02 1
"""
TEST_TAPER = """MATE WPTESTMAT
0.5876 1.39 0
TAPR WPAXIS
DX 0.4
DY -0.6
AN 23
CT 1 0.45
PT 1 0.035
PT 2 0.02
PT 4 0.018
RT 2 0.006
COAT WPTEST
WPTESTMAT 0.11 1 0 WPAXIS
"""
CODES = [*range(-7, 9), *range(101, 107), 110, 111, 112, 113, 121, 122, 123]
VARIANTS = {
    "jones": ("iris", {}, "x_axis", False),
    "offsets": ("sequential", {1: "WPTWO", 3: "WPTWO"}, "x_axis", False),
    "stack": ("sequential", {1: "WPSTACK", 3: "WPSTACK"}, "x_axis", True),
    "taper": ("sequential", {1: "WPTAPER", 3: "WPTAPER"}, "x_axis", False),
    "table": ("sequential", {1: "WPTABLE", 3: "WPTABLE"}, "z_axis", False),
    "ideal": ("sequential", {1: "I.75", 2: "WPSPLIT", 3: "WPIDEAL"}, "y_axis", False),
    "fold_stack": ("folded", {3: "WPSTACK", 5: "WPSTACK"}, "y_axis", True),
}
BASES = ("sequential", "iris", "reflective", "folded")


def _rays(zos, lens):
    fields = fast.field_points(lens)
    primary = lens.primary_wave
    probes = [(primary, 1, 0, 0), (primary, len(fields), 0.31, -0.47),
              (1, len(fields), -0.51, 0.29), (len(lens.active_wavelengths), 1, 0, 0.75)]
    result = []
    for wave, field, px, py in probes:
        hx, hy = fields[field - 1]
        surfaces = []
        for surface in range(1, len(lens.surfaces)):
            angle = zos.operand("RAID", surface, wave, [hx, hy, px, py])
            values = [zos.operand("CODA", surface, wave, [field, code, px, py]) for code in CODES]
            surfaces.append({"surface": surface, "angle_deg": angle, "coda": values})
        result.append({"wave": wave, "field": field, "normalized_field": [hx, hy], "pupil": [px, py], "surfaces": surfaces})
    return result


def _trace_analysis(text):
    surfaces = []
    for chunk in re.split(r"Tracing ray to surface ", text)[1:]:
        surface = int(chunk.partition(":")[0].split()[0])
        data = {"surface": surface}
        for key, pattern in (
            ("cos_incident", "Cosine of angle of incident ray"), ("cos_exit", "Cosine of angle of exit ray"),
            ("field_reflection_s", "Field Amplitude Reflection S"), ("field_reflection_p", "Field Amplitude Reflection P"),
            ("path_length", "Path length through"), ("alpha", "Internal absorption per"), ("it", "Internal Transmittance"),
            ("propagation_phase", "Propagation Phase Factors"), ("field_transmission_s", "Field Amplitude Transmission S"),
            ("field_transmission_p", "Field Amplitude Transmission P"), ("ray_transmission_s", "Ray Amplitude Transmission S"),
            ("ray_transmission_p", "Ray Amplitude Transmission P"), ("ray_reflection_s", "Ray Amplitude Reflection S"),
            ("ray_reflection_p", "Ray Amplitude Reflection P"), ("intensity", "Ray intensity out"),
        ):
            line = next((line for line in chunk.splitlines() if line.startswith(pattern)), "")
            if line:
                data[key] = [float(v) for v in line.split(":", 1)[1].partition("(")[0].split()]
        field = re.search(r"^E field after\s+\(Exr,Eyr,Ezr\):([^\n]+)\n\s*\(Exi,Eyi,Ezi\):([^\n]+)", chunk, re.M)
        incident = re.search(r"^E field before coating [(]xyz[)]\s+\(Exr,Eyr,Ezr\):([^\n]+)\n\s*\(Exi,Eyi,Ezi\):([^\n]+)", chunk, re.M)
        if incident:
            data["incident_xyz"] = [[float(v) for v in group.split()] for group in incident.groups()]
        if field:
            data["field_xyz"] = [[float(v) for v in group.split()] for group in field.groups()]
        surfaces.append(data)
    return {"settings": text.split("Wavelength ", 1)[-1].partition("All coordinates")[0].strip(), "surfaces": surfaces}


def _transmission(text):
    match = re.search(r"Grid Size\s*:\s*(\d+) x (\d+)", text)
    rows = re.findall(r"Transmission at\s+([\d.]+):\s*([\d.eE+-]+)", text.partition("Chief Ray")[0])
    if not match or not rows:
        raise ValueError("OpticStudio did not export the transmission grid")
    return {"grid": [int(v) for v in match.groups()], "unpolarized": "Field is unpolarized" in text,
            "field_major_wave_transmission": [[float(w), float(t)] for w, t in rows]}


def _report(zos, name, path):
    status = zos.analysis(name, {}, path)
    if not status["text_file"]:
        raise ValueError(f"OpticStudio did not export {name}")
    return zmx.decode_zmx_bytes(path.read_bytes()).replace("\r\n", "\n").replace("\r", "")


def _curves(zos, directory):
    curves = []
    for surface, suffix, reverse in ((1, "Angle", False), (1, "Angle", True), (3, "Angle", False), (1, "Wavelength", False)):
        for quantity in ("Reflection", "Transmission", "Absorption", "Phase"):
            name = f"{quantity}vs{suffix}"
            settings = {"Surface": surface, "ReverseDirection": reverse}
            if suffix == "Angle":
                settings.update(Wavelength=2, MaxAngle=80.0)
            else:
                settings.update(Angle=32.0)
            path = directory / "curve.txt"
            data = zos.analysis(name, settings, path)
            series = []
            for line in data["series"]:
                indices = (0, 25, 100, 200, 280, 350, 400)
                series.append({"description": line["description"], "x": [line["x"][i] for i in indices],
                               "y": {k: [y[i] for i in indices] for k, y in line["y"].items()}})
            if not series:
                raise ValueError(f"OpticStudio did not export {name} curves")
            text = zmx.decode_zmx_bytes(path.read_bytes())
            header = [line.strip() for line in text.splitlines() if line.startswith(("Wavelength:", "Angle of Incidence:", "Incident media:", "Substrate "))]
            curves.append({"name": name, "settings": settings, "report_header": header, "series": series})
    return curves


def _probe_data(zos, catalog):
    base = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    base["surfaces"] = [{"radius": "inf", "thickness": 4, "material": "N-BK7", "stop": True},
                        {"radius": "inf", "thickness": 10}]
    base["fields"] = {"type": "angle", "y": [0.0]}
    glasses = {"N-BK7": [0.3001, 0.301, 0.3025, 0.305, 0.3075, 0.31, 0.3125, 0.315, 0.325],
               "BAF50": [0.35, 0.35375, 0.3575, 0.36125, 0.365, 0.3675, 0.3725, 0.375, 0.385]}
    bulk_data = {}
    for glass, waves in glasses.items():
        bulk = []
        base["wavelengths"] = {"um": waves, "weights": [1.0] * len(waves), "primary": 1}
        for thickness in (4.0, 12.5):
            base["surfaces"][0]["thickness"] = thickness
            zos.build(prescription.normalize(base))
            zos.system.LDE.GetSurfaceAt(1).Material = glass
            if str(zos.system.LDE.GetSurfaceAt(1).Material) != glass:
                raise ValueError(f"OpticStudio did not set {glass}")
            for wave, um in enumerate(waves, 1):
                if zos.operand("INDX", 1, wave, []) <= 1.4:
                    raise ValueError(f"{glass} index unavailable at {um} um")
                incident = zos.operand("CODA", 1, wave, [1, 0])
                interface = zos.operand("CODA", 2, wave, [1, 2])
                transmitted = zos.operand("CODA", 2, wave, [1, 0])
                bulk.append([um, thickness, incident, interface, transmitted])
        bulk_data[glass] = bulk

    base["coating_file"] = catalog.name
    base["surfaces"][0]["coating"] = "WPIDEAL"
    base["fields"]["y"] = [0.0, 0.000001, 0.001, 0.005, 0.00572, 0.00574, 0.00810, 0.00811, 0.01, 2.0]
    base["wavelengths"] = {"um": [0.5876], "weights": [1.0], "primary": 1}
    codes = [0, 8, *range(101, 107)]
    normal = []
    for jx, jy, phase in ((1, 0, 0), (0, 1, 0), (0.6, 0.8, 0), (0.6, 0.8, 90)):
        base["polarization"] = dict(unpolarized=False, jx=jx, jy=jy, x_phase=0.0, y_phase=phase,
                                   method="x_axis", convert_thin_film_phase=False)
        zos.build(prescription.normalize(base))
        for field, angle in enumerate(base["fields"]["y"], 1):
            values = [zos.operand("CODA", 1, 1, [field, code, 0, 0]) for code in codes]
            normal.append([jx, jy, phase, angle, values])
    mirror = []
    folded = json.loads((ROOT / "cases" / "folded.json").read_text(encoding="utf-8"))
    folded["coating_file"] = catalog.name
    for name in ("WPBACK1", "WPBACK2", "WPTWO", "WPTWOB", "WPFOUR", "WPFOURB", "WPSTACK", "WPLOOPB"):
        folded["surfaces"][2]["coating"] = name
        zos.build(prescription.normalize(folded))
        values = [zos.operand("CODA", 3, 2, [1, code, 0, 0]) for code in CODES]
        mirror.append([name, values])
    return {"source": "OpticStudio 24.1.0 ZOS-API, plate derived from sequential; mirror from folded",
            "mirror_codes": CODES, "mirror": mirror,
            "bulk_columns": ["um", "thickness_mm", "coda1_total", "coda2_interface", "coda2_total"], "bulk": bulk_data["N-BK7"], "bulk_baf50": bulk_data["BAF50"],
            "coating_text": COATING, "normal_coating": "WPIDEAL", "codes": codes,
            "normal_columns": ["jx", "jy", "y_phase_deg", "field_y_deg", "coda"], "normal": normal}


def _set_jones(zos):
    lde = zos.zosapi().Editors.LDE
    row = zos.system.LDE.GetSurfaceAt(6)
    if not row.ChangeType(row.GetSurfaceTypeSettings(lde.SurfaceType.JonesMatrix)):
        raise ValueError("OpticStudio did not set Jones Matrix")
    for n, value in enumerate((0.45, 0.15, -0.30, 0.20, 0.15, -0.1, 0.72, -0.05), 1):
        row.GetSurfaceCell(getattr(lde.SurfaceColumn, f"Par{n}")).DoubleValue = value


def _offsets(zos):
    for surface, rows in ((1, [(1.1, 0.03, -0.02), (0.8, 0.045, 0.01)]), (3, [(0.91, -0.035, -0.05), (1.2, -0.12, 0.015)])):
        coating = zos.system.LDE.GetSurfaceAt(surface).CoatingData
        coating.UseLayerMultiplierAndOffsets = True
        for layer, values in enumerate(rows, 1):
            settings = coating.GetLayerSettings(layer)
            settings.ThicknessMultiplier, settings.IndexOffset, settings.ExtinctionOffset = values
            if not coating.SetLayerSettings(layer, settings):
                raise ValueError("OpticStudio did not set coating modifiers")


def _constraints(zos):
    rows = []
    for family in ("CM", "CI", "CE"):
        for boundary in ("GT", "LT", "VA"):
            surfaces = [(1, 1), (1, 2), (3, 2)]
            if boundary != "VA":
                surfaces.extend(((0, 0), (1, 0), (3, 0)))
            for surface, layer in surfaces:
                for target in ([-1.0, 2.0] if boundary != "VA" else [0.0]):
                    rows.append({"type": family + boundary, "params": [surface, layer], "target": target})
    zos.merit_clear()
    numbers = zos.merit_append(rows)
    actual = {r["row"]: r for r in zos.merit_rows()}
    return [[r["type"], *r["params"], r["target"], actual[n]["value"]] for r, n in zip(rows, numbers, strict=True)]


def _transmission_grid(zos):
    pupil = [(i / 16, j / 16) for i in range(-16, 17) for j in range(-16, 17) if i*i + j*j <= 256]
    result = []
    for field in (1, 2):
        for wave in (1, 2, 3):
            intensities = [zos.operand("CODA", 0, wave, [field, 0, px, py]) for px, py in pupil]
            result.append([field, wave, fsum(intensities) / len(pupil)])
    return {"ray_count": len(pupil), "field_wave_mean_coda": result}


def _taper_probe(zos, catalog):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["coating_file"] = catalog.name
    p["surfaces"][0]["radius"] = 13
    p["surfaces"][0]["coating"] = "WPTEST"
    zos.build(prescription.normalize(p))
    rows = []
    for px, py in ((0, 0), (-0.75, 0.2), (0.6, 0.35), (0.25, -0.7), (0, 1)):
        data = [0, 0, px, py]
        x, y, angle = (zos.operand(k, 1, 2, data) for k in ("REAX", "REAY", "RAID"))
        real, imag = (zos.operand("CODA", 1, 2, [1, k, px, py]) for k in (-4, -5))
        rows.append([px, py, x, y, angle, real, imag])
    return {"source": "OpticStudio 24.1.0 ZOS-API; surface 1 of sequential", "radius": 13, "index": zos.operand("INDX", 1, 2, []),
            "coating_text": TEST_TAPER, "wave": 0.5876, "rows": rows, "columns": ["px", "py", "x", "y", "angle", "ts_real", "ts_imag"]}


def _phases(zos, catalog):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["coating_file"] = catalog.name
    p["surfaces"][0]["coating"] = "WPSPLIT"
    p["surfaces"][2]["coating"] = "WPTWO"
    zos.build(prescription.normalize(p))
    pol = zos.system.SystemData.Polarization
    pol.Unpolarized = False
    codes = [101, 102, 103, 104, 110, 111, 112, 113]
    rows = []
    for weak_y in (False, True):
        for angle in (1, 30, 45, 80, 90, 120, 175, -45):
            pol.XPhase, pol.YPhase = ((20.0, angle) if weak_y else (angle, 20.0))
            lo, hi = 1e-18, 1.0
            for _ in range(45):
                weak = (lo * hi)**0.5
                pol.Jx, pol.Jy = ((1.0, weak) if weak_y else (weak, 1.0))
                out = zos.operand("CODA", 1, 2, [1, 112 if weak_y else 111, 0, 0])
                if out == 0.0:
                    lo = weak
                else:
                    hi = weak
            for weak in (lo, hi):
                pol.Jx, pol.Jy = ((1.0, weak) if weak_y else (weak, 1.0))
                values = [zos.operand("CODA", 1, 2, [1, c, 0, 0]) for c in codes]
                rows.append([float(pol.Jx), float(pol.Jy), float(pol.XPhase), float(pol.YPhase), values])
    z_rows = []
    z_codes = [105, 106, 113]
    for phase in (20.0, 45.0, 90.0):
        pol.Jx, pol.XPhase, pol.YPhase = 1.0, 0.0, phase
        lo, hi = 1e-18, 1.0
        for _ in range(45):
            weak = (lo * hi)**0.5
            pol.Jy = weak
            if zos.operand("CODA", 1, 2, [3, 113, 0, 0]) == 0.0:
                lo = weak
            else:
                hi = weak
        for weak in (lo, hi):
            pol.Jy = weak
            values = [zos.operand("CODA", 1, 2, [3, code, 0, 0]) for code in z_codes]
            z_rows.append([weak, phase, values])
    family = []
    mfe = zos.system.MFE
    enums = zos.zosapi().Editors.MFE
    ops = ("CMVA", "CMGT", "CMLT")
    for op in ops:
        for surface, layer in ((0, 0), (1, 0), (1, 1), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2)):
            if op == "CMVA" and (surface == 0 or layer == 0):
                continue
            for target in ((0.0,) if op == "CMVA" else (-1.0, 2.0)):
                mfe.DeleteAllRows()
                row = mfe.GetOperandAt(1)
                row.ChangeType(getattr(enums.MeritOperandType, op))
                s, l = (row.GetOperandCell(getattr(enums.MeritColumn, k)) for k in ("Param1", "Param2"))
                s.IntegerValue = surface
                l.IntegerValue = layer
                row.Target = target
                mfe.CalculateMeritFunction()
                family.append([op, surface, layer, int(s.IntegerValue), int(l.IntegerValue), target, float(row.Value)])
    direct = [[op, s, l, zos.operand(op, s, l, [])] for op in ops for s, l in ((0, 0), (1, 0), (1, 1), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2))]
    return {"source": "OpticStudio 24.1.0 ZOS-API", "base": "sequential", "coatings": {"1": "WPSPLIT", "3": "WPTWO"},
            "codes": codes, "columns": ["jx", "jy", "x_phase", "y_phase", "coda"], "rows": rows,
            "constraint_columns": ["op", "requested_surface", "requested_layer", "actual_surface", "actual_layer", "target", "value"],
            "constraints": family, "direct": direct, "z_field": 3, "z_codes": z_codes, "z_rows": z_rows}


def _build_offsets(zos, catalog):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["coating_file"] = catalog.name
    p["polarization"] = dict(unpolarized=False, jx=0.6, jy=0.8, x_phase=23.0, y_phase=-52.0,
                             method="x_axis", convert_thin_film_phase=False)
    for i in (0, 2):
        p["surfaces"][i]["coating"] = "WPTWO"
    zos.build(prescription.normalize(p))
    _offsets(zos)


def _coda_inputs(zos, catalog):
    _build_offsets(zos, catalog)
    px, py = 0.31, -0.47
    defined = [*range(1, 9), *range(101, 107), *range(110, 114), *range(121, 124)]
    undefined = [9, 100, 120, 124]
    codes = [0, *defined, *(-code for code in defined), *undefined, *(-code for code in undefined)]
    values = [zos.operand("CODA", 3, 2, [3, c, px, py]) for c in codes]
    rows = []
    for surface, wave, field in ((-1, 2, 3), (0, 2, 3), (1, 2, 3), (3, 2, 3), (4, 2, 3), (5, 2, 3),
                                 (3, -1, 3), (3, 1, 3), (3, 3, 3), (3, 4, 3),
                                 (3, 2, -1), (3, 2, 1), (3, 2, 4)):
        rows.append([surface, wave, field, zos.operand("CODA", surface, wave, [field, 0, px, py])])
    return {"source": "OpticStudio 24.1.0 ZOS-API", "base": "offsets", "pupil": [px, py], "surface_wave_field": [3, 2, 3],
            "codes": codes, "values": values, "boundary_columns": ["surface", "wave", "field", "coda0"], "bounds": rows}


def _constraint_probe(zos, catalog):
    _build_offsets(zos, catalog)
    codes = [0, 8, 101, 102, 110]
    coda = []
    for surface in (0, 4):
        for wave in (0, 1, 2, 3):
            for field in (0, 1, 2, 3):
                values = [zos.operand("CODA", surface, wave, [field, c, 0.31, -0.47]) for c in codes]
                coda.append([surface, wave, field, values])

    mfe = zos.system.MFE
    enums = zos.zosapi().Editors.MFE
    families = {}
    for coating in ("", "WPSPLIT"):
        row = zos.system.LDE.GetSurfaceAt(2)
        row.Coating = coating
        if str(row.Coating) != coating:
            raise ValueError("OpticStudio did not change the test interface")
        direct = []
        rows = []
        for group in ("CM", "CE", "CI"):
            for bound in ("VA", "GT", "LT"):
                op = group + bound
                for surface in (0, 1, 2, 3, 4):
                    for layer in (0, 1, 2, 3, 400):
                        if coating and surface != 2:
                            continue
                        direct.append([op, surface, layer, zos.operand(op, surface, layer, [])])
                        if bound != "VA" and surface != 2 and layer not in (0, 3):
                            continue
                        for target in ((0.0,) if bound == "VA" else (-0.33, 1.5)):
                            mfe.DeleteAllRows()
                            row = mfe.GetOperandAt(1)
                            row.ChangeType(getattr(enums.MeritOperandType, op))
                            s, l = (row.GetOperandCell(getattr(enums.MeritColumn, k)) for k in ("Param1", "Param2"))
                            s.IntegerValue, l.IntegerValue, row.Target = surface, layer, target
                            mfe.CalculateMeritFunction()
                            rows.append([op, surface, layer, int(s.IntegerValue), int(l.IntegerValue), target, float(row.Value)])
        families[coating or "uncoated"] = {"rows": rows, "direct": direct}
    return {"source": "OpticStudio 24.1.0 ZOS-API", "base": "offsets", "pupil": [0.31, -0.47], "codes": codes,
            "coda_columns": ["surface", "wave", "field", "values"], "coda": coda,
            "columns": ["op", "surface", "layer", "actual_surface", "actual_layer", "target", "value"],
            "surface2_coating": families}


def _evanescent(zos, catalog, directory):
    records = []
    for mirror in (False, True):
        for coating in ("WPEVA", "WPEVB"):
            p = json.loads((ROOT / "cases" / "folded.json").read_text(encoding="utf-8"))
            p["coating_file"] = catalog.name
            p["surfaces"][2]["coating"] = coating
            if not mirror:
                p["surfaces"] = p["surfaces"][:3]
                p["surfaces"][2].update(material="N-BK7", thickness=2.0)
            for convert in (False, True):
                p["polarization"] = dict(unpolarized=False, jx=0.6, jy=0.8, method="x_axis", convert_thin_film_phase=convert)
                zos.build(prescription.normalize(p))
                text = _report(zos, "PolarizationRayTrace", directory / "ray.txt")
                block = text.split("Tracing ray to surface 3:", 1)[-1].split("Tracing ray to surface ", 1)[0]
                values = {}
                for line in block.splitlines():
                    if line.startswith(("Field Amplitude ", "Ray Amplitude ", "Cosine of angle of incident", "Cosine of angle of exit")):
                        name, value = line.split(":", 1)
                        values[name.strip()] = value.strip()
                if len(values) != 10:
                    raise ValueError("incomplete evanescent-film trace export")
                records.append({"mirror": mirror, "convert": convert, "coating": coating, "surface": 3,
                                "substrate_index": None if mirror else zos.operand("INDX", 3, 2, []), "report": values})
    return {"source": "OpticStudio 24.1.0 ZOS-API Polarization Ray Trace, folded case", "wave": 0.5876,
            "incident_index": 1.0, "coating_text": EVANESCENT, "cases": records}


def _ellipse_probe(zos, catalog, directory):
    p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
    p["coating_file"] = catalog.name
    p["surfaces"][0]["coating"] = "WPSPLIT"
    zos.build(prescription.normalize(p))
    polar = zos.system.SystemData.Polarization
    polar.Unpolarized = False
    codes = [101, 102, 103, 104, 110, 121, 122, 123]
    rows = []
    for x, y in ((1, 0), (0, 1), (0.6, 0.8), (1e-6, 1), (1e-12, 1), (1, 1e-12)):
        for phase in (0, 1e-9, 1e-5, 0.01, 30, 90, 180):
            polar.Jx, polar.Jy, polar.XPhase, polar.YPhase = x, y, phase, phase
            values = [zos.operand("CODA", 1, 2, [1, code, 0, 0]) for code in codes]
            rows.append([x, y, phase, values])
    spaced_catalog = catalog.with_name("SAOS WP7 QUOTED.DAT")
    handle = spaced_catalog.open("x", encoding="utf-16")
    try:
        with handle:
            handle.write(COATING)
        p["coating_file"] = spaced_catalog.name
        zos.build(prescription.normalize(p))
        native = directory / "quoted.zmx"
        zos.export_native(native)
        lines = [s for s in zmx.decode_zmx_bytes(native.read_bytes()).splitlines() if s.startswith(("POLS", "COFN"))]
    finally:
        spaced_catalog.unlink()
    return {"codes": codes, "columns": ["jx", "jy", "common_phase_deg", "coda"], "coating": "WPSPLIT",
            "rows": rows, "quoted_native_records": lines}


def _pupil(zos, directory):
    text = _report(zos, "PolarizationPupilMap", directory / "pupil.txt")
    header, table = text.split("   Px", 1)
    lines = [line for line in table.splitlines()[1:] if line.strip()]
    selected = [line for line in lines if line.split()[:2] in (["0.000", "0.000"], ["0.375", "-0.250"], ["-0.250", "0.625"], ["0.500", "0.500"])]
    if len(selected) != 4:
        raise ValueError("OpticStudio did not export requested pupil map points")
    polar = zos.system.SystemData.Polarization
    codes = list(range(101, 107))
    basis = []
    for x, y in ((1.0, 0.0), (0.0, 1.0)):
        polar.Jx, polar.Jy, polar.XPhase, polar.YPhase = x, y, 0.0, 0.0
        for line in selected:
            px, py = map(float, line.split()[:2])
            basis.append([x, y, px, py, [zos.operand("CODA", 0, 2, [1, c, px, py]) for c in codes]])
    return {"settings": header.split("Wavelength", 1)[1].strip(), "columns": ["Px", "Py", "Ex", "Ey", "Intensity", "Phase (Deg)", "Orientation"],
            "rows": [[float(value) for value in line.split()] for line in selected], "basis_codes": codes,
            "basis_columns": ["jx", "jy", "px", "py", "coda"], "basis": basis}


def _illumination(zos, directory):
    variants = {}
    for name in ("uniform", "gaussian", "cosine_cubed", "vignetted"):
        p = json.loads((ROOT / "cases" / "sequential.json").read_text(encoding="utf-8"))
        if name == "vignetted":
            p["fields"]["vignetting"] = {"vdx": [0.03, -0.075, 0.12], "vdy": [-0.04, 0.06, -0.03],
                                         "vcx": [0.1, 0.2, 0.35], "vcy": [0.0, 0.1, 0.2], "van": [0, 12, -24]}
        else:
            p["apodization"] = {"type": name}
            if name == "gaussian":
                p["apodization"]["factor"] = 0.8
        zos.build(prescription.normalize(p))
        path = directory / "lens.zmx"
        zos.export_native(path)
        lines = zmx.decode_zmx_bytes(path.read_bytes())
        ray_intensity = [[field, px, py, zos.operand("CODA", 0, 2, [field, 8, px, py])]
                         for field in (1, 3) for px, py in ((0, 0), (-0.5, 0.25), (0, 1))]
        variants[name] = {"zmx": lines, "transmission": _transmission(_report(zos, "Transmission", directory / "trans.txt")),
                          "field_px_py_coda8": ray_intensity}
    return {"source": "OpticStudio 24.1.0 ZOS-API", "base": "sequential", "variants": variants}


def _modes(zos, directory):
    cases = {}
    for name in ("mixed", "non_sequential"):
        zos.load(ROOT / "cases" / f"{name}.zmx")
        data = {"mode": str(zos.system.Mode)}
        for analysis, parse in (("PolarizationRayTrace", _trace_analysis), ("Transmission", _transmission)):
            run = zos.system.Analyses.New_Analysis(getattr(zos.zosapi().Analysis.AnalysisIDM, analysis))
            if run is None:
                data[analysis] = None
                continue
            try:
                run.ApplyAndWaitForCompletion()
                path = directory / "mode.txt"
                if not run.GetResults().GetTextFile(str(path)):
                    raise ValueError(f"OpticStudio did not export {name}/{analysis}")
                text = zmx.decode_zmx_bytes(path.read_bytes()).replace(chr(13), "")
                data[analysis] = parse(text)
            finally:
                run.Close()
        cases[name] = data
    return {"source": "OpticStudio 24.1.0 ZOS-API", "cases": cases}


def _save(directory, path, data):
    output = directory / "truth.json"
    output.write_text(json.dumps(data, separators=(",", ":"), allow_nan=False) + chr(10), encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    output.replace(path)


def record(zos, names=()):
    names = names or (*BASES, *VARIANTS, "probes", "modes", "ellipse", "taper_terms", "illumination", "phases", "constraints", "evanescent", "coda_inputs")
    unknown = set(names).difference((*BASES, *VARIANTS, "probes", "modes", "ellipse", "taper_terms", "illumination", "phases", "constraints", "evanescent", "coda_inputs"))
    if unknown:
        raise ValueError(f"unknown polar fixtures: {sorted(unknown)}")
    TARGET.mkdir(parents=True, exist_ok=True)
    folder = Path.home() / "Documents" / "Zemax" / "Coatings"
    catalog = folder / "SAOS_WP7_FIXTURE.DAT"
    with tempfile.TemporaryDirectory(dir=TARGET) as temp:
        directory = Path(temp)
        output = catalog.open("x", encoding="utf-16")
        try:
            with output:
                output.write(COATING + TEST_TAPER + EVANESCENT)
            for name in names:
                if name == "coda_inputs":
                    _save(directory, TARGET / "probes" / "coda_inputs.json", _coda_inputs(zos, catalog))
                    continue
                if name == "evanescent":
                    _save(directory, TARGET / "probes" / "evanescent.json", _evanescent(zos, catalog, directory))
                    continue
                if name == "constraints":
                    _save(directory, TARGET / "probes" / "constraints.json", _constraint_probe(zos, catalog))
                    continue
                if name == "phases":
                    _save(directory, TARGET / "probes" / "phases.json", _phases(zos, catalog))
                    continue
                if name == "illumination":
                    _save(directory, TARGET / "probes" / "illumination.json", _illumination(zos, directory))
                    continue
                if name == "taper_terms":
                    _save(directory, TARGET / "probes" / "taper_terms.json", _taper_probe(zos, catalog))
                    continue
                if name == "ellipse":
                    _save(directory, TARGET / "probes" / "ellipse.json", _ellipse_probe(zos, catalog, directory))
                    continue
                if name == "probes":
                    _save(directory, TARGET / "probes" / "normal_bulk.json", _probe_data(zos, catalog))
                    continue
                if name == "modes":
                    _save(directory, TARGET / "probes" / "modes.json", _modes(zos, directory))
                    continue
                base, coatings, method, convert = VARIANTS.get(name, (name, {}, None, False))
                p = json.loads((ROOT / "cases" / f"{base}.json").read_text(encoding="utf-8"))
                if coatings:
                    p["coating_file"] = catalog.name
                if method:
                    p["polarization"] = dict(unpolarized=False, jx=0.6, jy=0.8, x_phase=23.0, y_phase=-52.0,
                                             method=method, convert_thin_film_phase=convert)
                for i, coating in coatings.items():
                    p["surfaces"][i - 1]["coating"] = coating
                zos.build(prescription.normalize(p))
                if name == "jones":
                    _set_jones(zos)
                if name == "offsets":
                    _offsets(zos)
                saved = directory / "lens.zmx"
                zos.export_native(saved)
                text = zmx.decode_zmx_bytes(saved.read_bytes())
                lens = zmx.parse_text(text)
                data = {"source": "OpticStudio 24.1.0 ZOS-API", "base": base, "zmx": text, "codes": CODES,
                        "coating_text": COATING if coatings else "", "rays": _rays(zos, lens),
                        "polarization_ray_trace": _trace_analysis(_report(zos, "PolarizationRayTrace", directory / "ray.txt")),
                        "transmission": _transmission(_report(zos, "Transmission", directory / "transmission.txt"))}
                if name == "fold_stack":
                    data["transmission_grid"] = _transmission_grid(zos)
                if name == "offsets":
                    data["constraint_rows"] = _constraints(zos)
                if name in ("stack", "table"):
                    data["coating_analyses"] = _curves(zos, directory)
                if name == "stack":
                    data["pupil_map"] = _pupil(zos, directory)
                _save(directory, TARGET / f"{name}.json", data)
                print(f"[polar/{name}] recorded", flush=True)
        finally:
            catalog.unlink()
