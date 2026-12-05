"""几何能量与几何 MTF 的公开 ZOS-API 录入。"""

from __future__ import annotations

from record_rays import DEST, _analysis, _save


def record_energy(zos, lens, case, text_path):
    """在已打开的单实例中录入几何能量、MTF 的分析曲线和评价函数。"""
    results, operands = [], []
    waves = list(range(1, len(lens.active_wavelengths) + 1))
    for name in ("GeometricEncircledEnergy", "GeometricMtf", "GeometricMtfvsField"):
        run = zos.system.Analyses.New_Analysis(getattr(zos.zosapi().Analysis.AnalysisIDM, name))
        if run is None:
            results.append({"analysis": name, "available": False})
            continue
        run.Close()
        settings = [{}]
        if case not in ("mixed", "non_sequential"):
            settings.extend({"Wavelength": wave} for wave in waves)
            if name == "GeometricEncircledEnergy":
                settings.extend({"Type": kind, "ShowDiffractionLimit": False, "SampleSize": "S_32x32",
                                 "RadiusMaximum": 100.} for kind in ("Encircled", "X_Only", "Y_Only", "Ensquared"))
                settings.extend({"ReferTo": ref, "ShowDiffractionLimit": False}
                                for ref in ("ChiefRay", "Vertex"))
            elif name == "GeometricMtf":
                settings.append({"MultiplyByDiffractionLimit": False, "MaximumFrequency": 80., "SampleSize": "S_32x32"})
            else:
                settings.append({"MultiplyByDiffractionLimit": False, "FieldDensity": 5, "SampleSize": "S_32x32"})
        for options in settings:
            results.append(_analysis(zos, name, options, text_path))
    if case not in ("mixed", "non_sequential"):
        for w in (0, *waves):
            for f in range(1, len(lens.fields) + 1):
                for kind in range(1, 5):
                    for op, param in (("GENC", .8), ("GENF", 15.)):
                        for ref in (0, 1, 2, 3):
                            args = [f, param, kind, ref, 1]
                            operands.append([op, 1, w, args, zos.operand(op, 1, w, args)])
                for op in ("GMTA", "GMTS", "GMTT"):
                    for noscale in (0, 1):
                        args = [f, 20., noscale, 1]
                        operands.append([op, 1, w, args, zos.operand(op, 1, w, args)])
    _save(DEST / f"{case}_energy.json", {"case": case, "analyses": results, "operands": operands})
