"""保存补偿器的原生 DLS 报告、各端点实际处方及同时施加嵌套组的 MC 数据。"""

import json
from pathlib import Path

from rtc.zmx import decode_zmx_bytes
from saos import prescription
from toler_reports_truth import CASES, DEST, _analyze, _write
from toler_truth import _add


def record(zos, directory):
    records = {}
    for name in ("asphere", "mce1", "mce2", "nested"):
        folder = Path(directory).resolve() / name
        folder.mkdir(parents=True, exist_ok=True)
        if name == "nested":
            zos.load(CASES / "sequential.zmx")
            control = ("COMP", (3, 0, 0), -5., 5.)
        else:
            raw = json.loads((CASES / "sequential.json").read_text(encoding="utf-8"))
            if name.startswith("mce"):
                raw["configurations"] = [{"operand": "THIC", "params": [2], "values": [2., 4.]}]
                control = ("CMCO", (1, int(name[-1]), 0), -.3, .3)
            else:
                raw["surfaces"][0].update(type="EvenAspheric", params={"par2": 1e-7}, conic=-.2)
                control = ("CPAR", (1, 2, 0), -5e-5, 5e-5)
            zos.build(prescription.normalize(raw))
        ed = zos.system.TDE
        ed.RemoveOperandsAt(1, ed.NumberOfOperands)
        _add(zos, 1, *control)
        _add(zos, 2, "SEED", (271, 0, 0))
        probes = [("TRAD", (1, 0, 0), -.2, .3), ("TEDY", (1, 3, 0), -.07, .08)]
        if name == "nested":
            probes += [("TETX", (2, 3, 0), -.025, .032)]
        probes += [("TRAD", (2, 0, 0), 0., 0.)]
        for i, probe in enumerate(probes):
            _add(zos, 3 + 2*i, *probe)
            _add(zos, 4 + 2*i, "SAVE", (i+1, 0, 0))
        baseline = folder / "comp.zmx"
        zos.export_native(baseline)
        result = _analyze(zos, folder, baseline, comp="OptimizeAll_DLS", runs=4 if name == "nested" else 0)
        saved = []
        for i in range(1, 1 + len(probes)):
            saved.append([decode_zmx_bytes((folder / f"TSAV_{side}_{i:04}.zmx").read_bytes())
                          for side in ("MIN", "MAX")])
        records[name] = {"zmx": decode_zmx_bytes(baseline.read_bytes()), "saved": saved, **result}
    _write(DEST / "compensators.json", {"source": "OpticStudio 24.1 ZOS-API", "runs": records})
