"""通过公开 ZOS-API 录制稀疏衍射 MTF，记录单色、复色和无像差圆瞳。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from case_variants import CASES
from rtc.zmx import decode_zmx_bytes
from saos import prescription


TARGET = Path(__file__).parent / "fixtures/rtc/toler/differential/sparse_mtf.json"


def record(zos):
    result = {"source": "OpticStudio 2024 R1, ZOS-API MTFS and MTFT Grid=0",
              "columns": ["sampling", "wave", "field", "frequency", "MTFS", "MTFT"], "cases": {}}
    for case in ("sequential", "iris", "folded"):
        zos.load(CASES / f"{case}.zmx")
        fields = zos.system.SystemData.Fields.NumberOfFields
        waves = zos.system.SystemData.Wavelengths.NumberOfWavelengths
        rows = result["cases"][case] = []
        for sampling in range(1, 5):
            for wave in range(waves + 1):
                for field in range(1, fields + 1):
                    values = [zos.operand(op, sampling, wave, [field, 30, 0, 0]) for op in ("MTFS", "MTFT")]
                    rows.append([sampling, wave, field, 30, *values])
    lens = json.loads((CASES / "sequential.json").read_text())
    lens["fields"] = {"type": "angle", "y": [0]}
    lens["wavelengths"] = {"um": [.5876], "weights": [1], "primary": 1}
    lens["surfaces"] = [{"type": "Paraxial", "thickness": 100., "stop": True, "focal_length": 100., "opd_mode": 1}]
    with TemporaryDirectory() as directory:
        path = Path(directory) / "ideal.zmx"
        zos.build(prescription.normalize(lens))
        zos.system.SaveAs(str(path))
        cutoff = 1000 / (.5876 * zos.operand("WFNO", 0, 1, []))
        fractions = [0., .01, .03, .05, .1, .12, .15, .2, .25, .3, .4, .45, .5,
                     .55, .6, .65, .7, .75, .8, .85, .9, .95, .98, .99, 1., 1.01]
        frequencies = sorted({10., 20., 30., 40., 50., 60., *(f*cutoff for f in fractions)})
        result["ideal"] = {"zmx": decode_zmx_bytes(path.read_bytes()), "cutoff": cutoff,
                           "rows": [[s, f, zos.operand("MTFT", s, 1, [1, f, 0, 0])]
                                    for s in range(1, 6) for f in frequencies]}
    TARGET.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=TARGET.parent) as directory:
        stage = Path(directory) / TARGET.name
        stage.write_text(json.dumps(result, separators=(",", ":"), ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
        stage.replace(TARGET)
