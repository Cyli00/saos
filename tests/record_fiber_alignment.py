"""用带完整设置向量的 ZPL FICL 函数记录非圆纤芯、横移、倾斜与主光线对齐。"""

from pathlib import Path
from tempfile import TemporaryDirectory

from record_fiber import DEST, _lens
from record_rays import _save


def record(zos):
    baseline = [1, 2, 1, 0, .02, .02, 0., 0., 0., 0., 0., 0., 0., 0, 0, 0, .02, .02, 0]
    variations = {"center": {}, "asymmetric": {16: .025, 17: .023}, "source_angle": {6: .31, 7: -.13},
                  "receiver_tilt": {8: .27, 9: -.41}, "receiver_offset": {10: .001, 11: -.002, 12: .06},
                  "chief_receiver": {2: 2, 14: 1}, "chief_source": {2: 2, 13: 1, 14: 1}}
    vectors, values = [], []
    with TemporaryDirectory() as folder:
        native = _lens(Path(folder), "sequential_finite")
        directory = Path(zos.app.ZemaxDataDir) / "Macros"
        slots = iter(range(99, -1, -1))
        for name, changes in variations.items():
            for huygens in (0, 1):
                zos.load(native)
                vector = baseline.copy()
                for j, value in changes.items():
                    vector[j] = value
                vector[18] = huygens
                lines = [f"VEC1({j}) = {v:.17g}" for j, v in enumerate(vector)]
                lines.extend(("v = FICL(1)", "OPTRETURN 0, v"))
                for number in slots:
                    macro = directory / f"ZPL{number:02}.ZPL"
                    try:
                        handle = macro.open("x", encoding="ascii")
                    except FileExistsError:
                        continue
                    try:
                        with handle:
                            print(*lines, file=handle, sep="\n")
                        values.append(zos.operand("ZPLM", number, 0, []))
                    finally:
                        macro.unlink()
                    break
                else:
                    raise RuntimeError("no available ZPL merit macro number")
                vectors.append([name, vector])
    DEST.mkdir(parents=True, exist_ok=True)
    _save(DEST / "alignment.json", {"source": "OpticStudio 24.1 public ZPLM and FICL(vector)",
                                    "case": "sequential_finite",
                                    "rows": [[*row, val] for row, val in zip(vectors, values, strict=True)]})
