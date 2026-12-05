"""功率场图、瞳图与 POWF、POWP 的公开 ZOS-API 录入。"""

import math
import tempfile
import time
from pathlib import Path

from record_rays import CASES, DEST, _analysis, _save
from rtc import zmx
from saos.backend.zos import ZosBackend


def _columns(zos, name):
    mfe = zos.system.MFE
    api = zos.zosapi().Editors.MFE
    row = mfe.AddOperand()
    try:
        row.ChangeType(getattr(api.MeritOperandType, name))
        return [str(row.GetOperandCell(getattr(api.MeritColumn, f"Param{i}")).Header).strip() for i in range(1, 9)]
    finally:
        mfe.RemoveOperandAt(mfe.NumberOfOperands)


def record_power_maps(zos, lens, case, text_path):
    """录入默认分析和所有面、波长、18 个功率及焦长选择项。"""
    deadline = time.monotonic() + 300
    columns = {op: _columns(zos, op) for op in ("POWF", "POWP")}
    print(case, columns, flush=True)
    rows = []
    for name, labels in columns.items():
        for surface in lens.surfaces[1:]:
            for wave in range(1, len(lens.active_wavelengths) + 1):
                points = [(0., 0., 0., 0.), (0., .7, 0., 0.), (.3, .4, 0., 0.)]
                if name == "POWP":
                    points.extend([(0., 0., 0., .6), (.3, .4, -.2, .5)])
                for hx, hy, px, py in points:
                    values = []
                    for code in range(18):
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"power map recording exceeded 300 s for {case}")
                        table = dict(surf=surface.index, wave=wave, hx=hx, hy=hy, px=px, py=py, data=code)
                        params = [0 if not label else table[label.lower()] for label in labels]
                        value = zos.operand(name, int(params[0]), int(params[1]), params[2:])
                        values.append(value if math.isfinite(value) else None)
                    rows.append([name, surface.index, wave, hx, hy, px, py, values])
    analyses = [_analysis(zos, name, {}, text_path) for name in ("PowerPupilMapSettings", "PowerFieldMapSettings")]
    defaults = []
    for op, length in (("POWF", 3), ("POWP", 5)):
        for w in range(len(lens.active_wavelengths) + 1):
            for surface in (0, 1, 2):
                args = [0.]*length
                defaults.append([op, surface, w, args, zos.operand(op, surface, w, args)])
    _save(DEST / f"{case}_power.json", {"columns": columns, "operands": rows, "analyses": analyses, "defaults": defaults})
    print(case, len(rows)*18, flush=True)


if __name__ == "__main__":
    zos = ZosBackend()
    try:
        zos.start()
        with tempfile.TemporaryDirectory() as temp:
            for case in ("sequential", "iris", "reflective"):
                path = CASES / f"{case}.zmx"
                zos.load(path)
                record_power_maps(zos, zmx.parse(path), case, Path(temp) / "power.txt")
    finally:
        zos.close()
