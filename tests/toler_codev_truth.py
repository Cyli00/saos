"""用 CODE V TOR 重录 sequential 主波长、轴上、固定像面的厚度灵敏度，单位为波。"""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir

import numpy as np

from bench_codev import CodeV
from case_variants import CASES
from rtc import zmx
from rtc.system import OpticalSystem
from saos.backend import rtc_lens


def record(directory):
    """输出 CODE V 的缓冲表实数。唯一扰动是最后空气距离，不加补偿。"""
    lens = zmx.parse(CASES / "sequential.zmx")
    full = OpticalSystem(lens)
    for item in full.items:
        surface = lens.surface(item.index)
        surface.thickness = item.thickness
        surface.solves.clear()
        surface.solve_radius = surface.solve_thickness = 0
    lens.wavelengths = [(full.wavelength, 1.)]
    lens.primary_wave = lens.num_waves = lens.num_fields = 1
    lens.fields = lens.fields[:1]
    lens.vignetting = lens.vignetting[:1]
    text = rtc_lens.dump(lens).replace("\nPWAV ", "\nWAVM 2 0.55 0\nPWAV ", 1)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "sequential.zmx"
        path.write_bytes(rtc_lens.BOM + text.encode("utf-16-le"))
        with CodeV(Path(gettempdir()), 60) as cv:
            cv.command(f'in "C:/CodeV/macro/zemaxos_to_cv.seq" "{path}"')
            geometry = [[cv.number(f"({key} S{i.index})") for key in ("CUY", "THI", "IND")]
                        for i in full.items[:-1]]
            np.testing.assert_allclose(geometry, [[i.surface.curvature, i.thickness, i.n_after]
                                                  for i in full.items[:-1]], rtol=1e-9, atol=1e-9)
            wavelength = cv.number("(WL W1)")
            epd = cv.number("(EPD)")
            np.testing.assert_allclose([wavelength, epd], [full.wavelength * 1000, lens.aperture_value])
            commands = ["DLT S3 0.2", "TOR; FUL Y; DCS N; WBF B1 SEN; GO"]
            for command in commands:
                cv.command(command)
            listing = cv.command("BUF LIS B1")
            match = re.search(r"(?m)^\s*(\d+):\s+1 DLT 3\b.*?\bRMS\b", listing)
            if match is None:
                raise ValueError("TOR did not produce the requested DLT S3 sensitivity")
            columns = {"thickness_mm": 13, "change_plus": 14, "change_minus": 15, "nominal_rms": 18,
                       "rms_change_wavefront": 19, "ray_count": 23, "a": 26, "b": 27, "c": 28}
            data = {key: cv.number(f"(BUF.NUM B1 I{match[1]} J{col})") for key, col in columns.items()}
    result = {"source": "CODE V 2026 TOR", "case": "sequential", "wavelength_nm": wavelength, "epd_mm": epd,
              "surface_cuy_thi_ind": geometry, "commands": commands, "tor": data}
    with TemporaryDirectory(dir=directory) as stage:
        path = Path(stage) / "codev_sequential.json"
        path.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        path.replace(directory / path.name)
    return result


if __name__ == "__main__":
    record(Path(__file__).parent / "fixtures" / "rtc" / "toler" / "differential")
