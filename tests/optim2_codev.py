"""用 CODE V AUT 的原生误差函数优化，再用起型自带的 OpticStudio 向导行复评同一终点。"""

from __future__ import annotations

import json
import math
import re
import time
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import numpy as np

from bench_codev import CodeV
from optim2_truth import CASES, OUTPUT
from rtc import firstorder, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace
from saos.backend.rtc import RtcBackend
from saos.backend.rtc_aut import center_weighted_spot_rows
from saos.backend.rtc_merit import Evaluator


def _import_checks(cv, lens):
    system = OpticalSystem(lens)
    ns = int(cv.number("(num s)"))
    if ns != lens.surfaces[-1].index:
        raise ValueError("CODE V importer changed the number of surfaces")
    delta = max(abs(cv.number(f"({code} s{s.index})") - want) for s in lens.surfaces[1:-1]
                for code, want in (("cuy", s.curvature), ("thi", s.thickness)))
    efl, epd = cv.number("(efl)"), cv.number("(epd)")
    if delta > 1e-9 or not math.isclose(abs(efl), abs(firstorder.effl(system)), rel_tol=1e-6):
        raise ValueError("CODE V import surface geometry or focal length differs")
    n = int(cv.number("(num w)"))
    if n != len(lens.active_wavelengths) or int(cv.number("(num f)")) != len(lens.fields):
        raise ValueError("CODE V import changed the number of fields or wavelengths")
    waves = [cv.number(f"(wl w{i})") for i in range(1, n+1)]
    weights = np.array([cv.number(f"(wtw w{i})") for i in range(1, n+1)])
    ordered = np.array(sorted(lens.active_wavelengths, reverse=True))
    np.testing.assert_allclose(waves, ordered[:, 0]*1000, atol=1e-7, rtol=0)
    np.testing.assert_allclose(weights / weights.sum(), ordered[:, 1] / ordered[:, 1].sum(), atol=1e-12, rtol=0)
    ref = int(cv.number("(ref)"))
    np.testing.assert_allclose(waves[ref-1], system.wavelength*1000, atol=1e-7, rtol=0)
    target_epd = firstorder.entrance_pupil_diameter(system)
    if lens.aperture_type == "FLOA":
        cv.command(f"epd {target_epd:.17g}")
    np.testing.assert_allclose(cv.number("(epd)"), target_epd, atol=1e-9, rtol=0)
    error = 0.
    clipping_differences = 0
    sx, sy = system._field_scale()
    pupil = np.array([(0., 0.), (.56, .25), (-.34, .72), (.26, -.65)])
    for f, (x, y, _) in enumerate(lens.fields, 1):
        np.testing.assert_allclose([cv.number(f"(xan f{f})"), cv.number(f"(yan f{f})")], [x, y], atol=1e-10, rtol=0)
        block = trace(system, *pupil.T, x/(sx or 1), y/(sy or 1))
        for i, (px, py) in enumerate(pupil):
            cv.command(f"rsi w{ref} f{f} {px} {py}")
            reached = cv.number("(rer)") == 0
            if reached != (block.error[i] == 0):
                raise ValueError("CODE V import changed ray propagation")
            if reached:
                error = max(error, abs(cv.number("(x si)")-block.x[i, -1]), abs(cv.number("(y si)")-block.y[i, -1]))
                clipping_differences += bool(cv.number("(bls)")) != bool(block.vig[i])
    return {"surface_max_difference": delta, "codev_efl_mm": efl, "rtc_efl_mm": firstorder.effl(system),
            "imported_epd_mm": epd, "starting_epd_mm": target_epd, "wavelengths_nm": waves,
            "pupil": pupil.tolist(), "rays": len(pupil)*len(lens.fields), "ray_image_max_difference_mm": error,
            "clipping_differences": int(clipping_differences)}


def _run(cv, name, entry, directory, endpoints, zos):
    start = directory / (name+".zmx")
    start.write_text(entry["start"]["zmx"], encoding="utf-16")
    macro = Path("C:/CodeV/macro/zemaxos_to_cv.seq")
    if any(c in str(start) for c in ('"', ';', '\n')):
        raise ValueError("invalid path for the CODE V converter")
    report = cv.command(f'in "{macro}" "{start}"')
    if "NONSEQCO surface type not converted" in report:
        return {"case": name, "status": "unsupported", "reason": "NONSEQCO surface type not converted. Check data.",
                "converted_surface_count": int(cv.number("(num s)"))}
    lens = zmx.parse(start)
    checks = _import_checks(cv, lens)
    if checks["ray_image_max_difference_mm"] > 1e-7 and lens.aperture_type != "FLOA":
        raise ValueError(f"CODE V import ray mismatch on {name}: {checks}")
    keys = entry["variables"]
    commands, queries = [], []
    for key in keys:
        surface, parameter = key.split(".")
        set_code, get_code = {"radius": ("ccy", "rdy"), "thickness": ("thc", "thi"), "conic": ("kc", "k")}[parameter]
        commands.append(f"{set_code} s{int(surface)} 0")
        queries.append(f"({get_code} s{int(surface)})")
    cv.command("frz sa")
    cv.command("; ".join(commands))
    initial_values = [cv.number(query) for query in queries]
    outcome = cv.optimize(5)
    if outcome["stopped_by"] or not math.isfinite(outcome["final_error_um2"]):
        raise RuntimeError(f"incomplete CODE V AUT for {name}")
    report = cv.log[-1]["output"]
    cycles = max(map(int, re.findall(r"CYCLE NUMBER\s+(\d+)", report)))
    values = [cv.number(query) for query in queries]
    backend = RtcBackend(None, standalone=True)
    try:
        backend.load(start)
        expected = [backend.get_param(key) for key in keys]
        np.testing.assert_allclose(initial_values, expected, atol=1e-9, rtol=1e-10)
        start_merit = backend.merit_value()
        np.testing.assert_allclose(start_merit, entry["start"]["merit"], rtol=1e-7, atol=1e-10)
        for key, value in zip(keys, values, strict=True):
            backend.set_param(key, value)
        endpoint_merit = backend.merit_value()
        score = Evaluator(backend, center_weighted_spot_rows(backend.lens)).evaluate()
        native_score = {}
        if endpoints or zos is not None:
            endpoint_dir = endpoints or directory / "endpoints"
            endpoint_dir.mkdir(parents=True, exist_ok=True)
            endpoint = endpoint_dir / start.name
            backend.save_as(endpoint)
            if zos is not None:
                zos.load(endpoint)
                native_score["opticstudio_wizard_endpoint_mm"] = zos.merit_value()
                np.testing.assert_allclose(endpoint_merit, native_score["opticstudio_wizard_endpoint_mm"], atol=1e-12, rtol=1e-9)
    finally:
        backend.close()
    notes = []
    if lens.aperture_type == "FLOA":
        notes.append("The conversion macro fixes EPD. The start EPD is corrected to the native value; it stays fixed during AUT.")
    if "Frozen Thickness Violations" in report:
        notes.append("CODE V reported frozen thickness violations on fixed elements.")
    if name in ("sequential_full", "sequential_full_solve"):
        notes.append("AUT uses its native general thickness constraints; the wizard uses explicitly weighted boundary rows.")
    return {"case": name, "objective": "CODE V AUT ERR CDV, native general constraints; OpticStudio centroid wizard rescored by rtc",
            "variables": keys, "initial_values": initial_values, "final_values": values, "import_checks": checks,
            "max_cycles": 5, "cycles": cycles, **outcome, "wizard_start_mm": start_merit, "wizard_endpoint_mm": endpoint_merit,
            "rtc_aut_endpoint_um2": 2e6*score.merit**2 if math.isfinite(score.merit) else None,
            "notes": notes, **native_score}


def record(names=(), *, endpoints=None, zos=None):
    names = tuple(dict.fromkeys(names or CASES))
    if unknown := set(names)-set(CASES):
        raise ValueError(f"unknown optim2 cases {sorted(unknown)}")
    directory = TemporaryDirectory(prefix="rtc-optim2-codev-")
    try:
        with CodeV(Path(directory.name), 60) as cv:
            for name in names:
                entry = json.loads((OUTPUT / (name+".json")).read_text(encoding="utf8"))
                row = _run(cv, name, entry, Path(directory.name), endpoints, zos)
                with NamedTemporaryFile(dir=OUTPUT, delete=False) as file:
                    temporary = Path(file.name)
                try:
                    temporary.write_text(json.dumps(row, allow_nan=False, separators=(",", ":"))+"\n", encoding="utf8")
                    temporary.replace(OUTPUT / ("codev-"+name+".json"))
                finally:
                    temporary.unlink(missing_ok=True)
                print(f"{name}: {row.get('final_error_um2', row.get('reason'))}", flush=True)
    finally:
        for attempt in range(6):
            try:
                directory.cleanup()
                break
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(.25 * (1 + attempt))
