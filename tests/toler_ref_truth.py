"""由 MFE 单元格标题和 TDE SAVE 镜头记录被重编号的操作数参数。"""

from pathlib import Path

from rtc import zmx
from toler_reports_truth import CASES, DEST, _analyze, _write
from toler_truth import _add


def _headers(zos):
    mfe = zos.system.MFE
    enum = zos.zosapi().Editors.MFE.MeritColumn
    columns = [getattr(enum, f"Param{i}") for i in range(1, 9)]
    return {str(row.Type): [str(row.GetOperandCell(c).Header).strip() for c in columns]
            for row in (mfe.GetOperandAt(i) for i in range(1, mfe.NumberOfOperands + 1))}


def record(zos, directory):
    records = {}
    for name in ("custom", "wizard"):
        folder = Path(directory).resolve() / name
        folder.mkdir(parents=True, exist_ok=True)
        zos.load(CASES / "sequential.zmx")
        zos.merit_clear()
        if name == "wizard":
            zos.merit_wizard({"data": "Spot Radius", "rings": 1, "arms": 6, "glass": [1., 10., .25],
                              "air": [.1, 100., .05], "assume_axial_symmetry": False})
        else:
            rows = [{"type": "EFFL", "params": [0, 2], "target": 95., "weight": 1.},
                    {"type": "REAY", "params": [4, 2, 0., .7, 0., .3], "target": 1., "weight": 1.},
                    {"type": "REAY", "params": [3, 2, 0., .7, 0., .3], "target": 0., "weight": 0.},
                    {"type": "TTHI", "params": [2, 3], "target": 97., "weight": 0.}]
            families = [
                ("REAX REAZ RAGX RAGY RAGZ RAID", [3, 2, 0., .5, .2, .2]),
                ("CTVA CVVA COVA CTGT CTLT CVGT CVLT COGT COLT DMVA ETVA", [3]),
                ("PMVA PMGT PMLT", [3, 2]), ("TOTR", []),
                ("MNCT MNCG MNCA MXCT MXCG MXCA MNET MNEG MNEA MXET MXEG MXEA ZTHI TTVA TTGT TTLT TGTH VOLU", [2, 3]),
                ("SUMM DIFF PROD DIVI", [1, 2]), ("ABSO SQRT OPGT OPLT", [2]),
            ]
            rows += [{"type": op, "params": params, "target": 0., "weight": 0.}
                     for names, params in families for op in names.split()]
            zos.merit_add(rows)
        headers = _headers(zos)
        ed = zos.system.TDE
        ed.RemoveOperandsAt(1, ed.NumberOfOperands)
        _add(zos, 1, "SEED", (271, 0, 0))
        for i, (op, group) in enumerate([("TEDY", (1, 3, 0)), ("TETX", (1, 2, 0))]):
            _add(zos, 2*i+2, op, group, -.02, .035)
            _add(zos, 2*i+3, "SAVE", (i+1, 0, 0))
        baseline = folder / "nominal.zmx"
        zos.export_native(baseline)
        item = {"headers": headers, "nominal": zmx.decode_zmx_bytes(baseline.read_bytes()), "criteria": {}}
        for criterion in ("MeritFunction", "RMSSpotRadius"):
            result = _analyze(zos, folder, baseline, criterion=criterion, comp="None")
            item["criteria"][criterion] = result["sensitivity"]
            if criterion == "MeritFunction":
                item["mfe"] = [[r.raw for r in zmx.parse(folder / f"TSAV_MIN_{i:04}.zmx").mfe] for i in (1, 2)]
        records[name] = item
    _write(DEST / "merit_references.json", {"source": "OpticStudio 24.1 ZOS-API", "runs": records})
