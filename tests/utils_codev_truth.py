"""用 CODE V 2026 的 FORDER 宏录下逐面五阶像差及七阶球差。"""

from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from bench_codev import CodeV
from case_variants import CASES
from rtc import firstorder, zmx
from rtc.system import OpticalSystem
from saos.backend import rtc_lens

TARGET = Path(__file__).parent / "fixtures" / "rtc" / "utils"
TRANSVERSE = "SA3 TCO TAS SAG PTB DST SA5 TCO5 OTSA OSSA ECOM TAS5 SAG5 PTB5 DST5 SA7".split()
WAVE = "W040 W131 W220 W222 W311 W060 W151 W240 W242 W331 W333 W420 W422 W511 W080".split()


def _record(cv, case, directory):
    lens = zmx.parse(CASES / f"{case}.zmx")
    system = OpticalSystem(lens)
    for surface in lens.surfaces:
        surface.solves.clear()
        surface.solve_radius = surface.solve_thickness = 0
    source = directory / f"{case}.zmx"
    text = rtc_lens.dump(lens).replace("\nPWAV ", f"\nWAVM {len(lens.active_wavelengths) + 1} 0.55 0\nPWAV ", 1)
    source.write_bytes(rtc_lens.BOM + text.encode("utf-16-le"))
    cv.command(f'in "C:/CodeV/macro/zemaxos_to_cv.seq" "{source}"')
    geometry = [[cv.number(f"({key} S{s.index})") for key in ("CUY", "THI", "IND")] for s in system.items[:-1]]
    wanted = [[s.surface.curvature, s.thickness, s.n_after] for s in system.items[:-1]]
    np.testing.assert_allclose(geometry, wanted, rtol=1e-9, atol=1e-9)
    efl = cv.number("(EFL)")
    np.testing.assert_allclose(efl, firstorder.effl(system), rtol=1e-4)
    reference_wave = int(cv.number("(REF)"))
    wavelength_nm = cv.number(f"(WL W{reference_wave})")
    epd = cv.number("(EPD)")
    np.testing.assert_allclose([epd, wavelength_nm], [lens.aperture_value, system.wavelength*1000], rtol=1e-9)
    cv.command("THO")
    cv.command("in cv_macro:forder -1 -1 1 Y")
    surface_data = []
    for idx in range(1, int(cv.number("(FOC)")) + 1):
        cv.command(f"^utils_fifth == @fifth({idx},1)")
        surface_data.append({name: cv.number("^" + name) for name in TRANSVERSE + WAVE})
    paraxial_names = ("HMY", "HCY", "UMY", "UCY", "IMY", "ICY", "IND")
    return {
        "source": "CODE V 2026, THO and supplied FORDER / FIFTHDEF macro",
        "case": case, "geometry_cuy_thi_ind": geometry, "efl": efl, "epd": epd, "wavelength_nm": wavelength_nm,
        "paraxial": [{name: cv.number(f"({name} S{row.index})") for name in paraxial_names} for row in system.items[:-1]],
        "surfaces": surface_data[:-1], "sum": surface_data[-1],
    }


def main():
    TARGET.mkdir(exist_ok=True)
    with TemporaryDirectory() as temp:
        directory = Path(temp)
        with CodeV(directory.parent, 60) as cv:
            for case in ("sequential", "reflective"):
                data = _record(cv, case, directory)
                with TemporaryDirectory(dir=TARGET) as stage:
                    out = Path(stage) / f"codev_{case}.json"
                    out.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
                    out.replace(TARGET / out.name)


if __name__ == "__main__":
    main()
