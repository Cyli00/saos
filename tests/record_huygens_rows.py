"""用同一处方记录 Huygens 操作数、公开分析曲线和像面网格。"""

from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

from record_operand_truth import DEST
from record_rays import CASES, _save
from saos.backend.zos import _read_text_export


def record(zos):
    directory = DEST / "huygens"
    directory.mkdir(exist_ok=True)
    with TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        for case in ("sequential", "iris"):
            lens = scratch / f"{case}.zmx"
            lens.write_bytes((CASES / lens.name).read_bytes())
            zos.load(lens)
            rows, analyses = [], []
            for (wave, field), pupil, image, op in product(
                ((0, 2), (1, 1), (2, 2), (2, 3)), (1, 2), (1, 2), ("CEHX", "CEHY")
            ):
                data = [field, 0, pupil, image, 0]
                rows.append([op, 0, wave, data, zos.operand(op, 0, wave, data)])
            for (name, centroid), delta in product(
                (("HuygensPsf", False), ("HuygensPsf", True), ("HuygensMtf", True)), (0., 1., 2.)
            ):
                options = {"Field": 2, "Wavelength": 2, "PupilSampleSize": "S_32x32",
                           "ImageSampleSize": "S_32x32", "ImageDelta": delta}
                if name == "HuygensPsf":
                    options["UseCentroid"] = centroid
                path = scratch / (name + ".txt")
                path.unlink(missing_ok=True)
                result = zos.analysis(name, options, path)
                header = _read_text_export(path).splitlines()[:20] if path.exists() else []
                header = [line for line in header if not line.startswith(("File :", "Date :"))]
                analyses.append([name, options, result["grids"], result["series"], result["status"], header])
            for op, delta, k in product(("MTHS", "MTHT"), (1., 2.), range(17)):
                data = [2, k * 1000 / (32 * delta), 0, 0, delta]
                rows.append([op, 1, 2, data, zos.operand(op, 1, 2, data)])
            _save(directory / f"{case}.json", {"case": case, "rows": rows, "analyses": analyses})
            print(f"[Huygens] {case}: {len(rows)} rows and {len(analyses)} analyses", flush=True)
