"""记录待对账边界在 OpticStudio 上的逐项数值。"""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import case_variants

DIRECTORY = Path(__file__).parent / "fixtures" / "rtc" / "gaps"


def save(name, data):
    DIRECTORY.mkdir(exist_ok=True)
    with NamedTemporaryFile(dir=DIRECTORY, delete=False) as stream:
        stage = Path(stream.name)
    try:
        stage.write_bytes(data)
        stage.replace(DIRECTORY / name)
    finally:
        stage.unlink(missing_ok=True)


def ray_angles(zos):
    rows = {}
    for name in ("sequential", "iris", "folded", "reflective"):
        zos.load((case_variants.CASES / f"{name}.zmx").resolve())
        rows[name] = []
        for surface in range(1, zos.surface_count()):
            for wave in (1, 2):
                for pupil in ([0., 0., 0., 0.], [0., .6, -.2, .55], [.3, -.6, .4, -.32]):
                    rows[name].append([surface, wave, pupil, zos.operand("RAED", surface, wave, pupil)])
    save("ray-angles.json", json.dumps(rows, separators=(",", ":")).encode())


GROUPS = {"angles": ray_angles}
