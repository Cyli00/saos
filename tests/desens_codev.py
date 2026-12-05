"""在 CODE V 2026 实测 sequential 变体的 AUT、SAB 和波前微分系数。"""

import json
import re
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory, gettempdir
from time import perf_counter

import numpy as np

from bench_codev import CodeV
from case_variants import CASES
from rtc import zmx
from rtc.system import OpticalSystem
from saos.backend import rtc_lens


DLN = ("DLN S1 F .001", "DLN S2 F .001")
LIMITS = [f"@CU{s} == (CUY S{s});@CU{s} > -.1 < .1" for s in (1, 2, 3)]
PROBES = {
    "index_1": ([DLN[0]], 0, 1),
    "index_2": ([DLN[1]], 0, 1),
    "both": (DLN, 0, 1),
    "weight_2": (DLN, 0, 2),
    "half": (["DLN S1 F .0005", "DLN S2 F .0005"], 0, 1),
    "double": (["DLN S1 F .002", "DLN S2 F .002"], 0, 1),
    "defocus_plus": (DLN, .5, 1),
    "defocus_minus": (DLN, -.5, 1),
    "index_and_decenter": ([DLN[0], "DLX S2 F .02"], 0, 1),
    "orthogonal_decenters": (["DLX S1 F .02", "DLY S2 F .02"], 0, 1),
    "index_and_defocus": ([*DLN, "DLT S3 F .2"], 0, 1),
}
FIELD_PROBES = {
    "same_axis_decenters_5deg": ("DLX S1 F .08", "DLX S2 F .08"),
    "orthogonal_decenters_5deg": ("DLX S1 F .08", "DLY S2 F .08"),
    "index_and_decenter_5deg": ("DLN S1 F .001", "DLY S2 F .08"),
    "both_5deg": DLN,
}


def _command(cv, line):
    output = cv.command(line)
    if re.search(r"(?im)^\s*(?:错误\s*[:：]|.*Sequence aborted)", output):
        raise ValueError(f"CODE V failed for {line}\n{output[-2000:]}")
    return output


def _aut(cv, weight, cycles):
    settings = ["AUT", "WFR Y", *LIMITS, "EFL = 100", "CT S3 > 70 < 130",
                f"MXC {cycles}", "IMP .001"]
    if weight is not None:
        settings.append(f"SAB FA {weight}")
    command = ";".join([*settings, "GO"])
    before = perf_counter()
    output = _command(cv, command)
    elapsed = perf_counter() - before
    finish = re.search(r"Normal AUTO Completion\s*-\s*([^\r\n]+)", output)
    if finish is None:
        raise ValueError(f"Incomplete CODE V AUT: {output[-800:]}")
    result = {"command": command, "completion": finish[1], "cycle": max(map(
        int, re.findall(r"CYCLE NUMBER (\d+)", output)))}
    for label, field in [("ERR. F.", "merit"), ("ABERR F.", "aberration"), ("SAB F.", "sab")]:
        values = [float(value) for value in re.findall(re.escape(label) + r"\s*=\s*([0-9+Ee.-]+)", output)]
        if values:
            result[field] = {"start": values[0], "end": values[-1]}
    if "merit" not in result or (weight is not None and "sab" not in result):
        raise ValueError(f"Missing AUT error function for {command}")
    return result, elapsed


def _abc(cv, path, n):
    terms = ["^c", *[f"^a({i},{j})" for i in range(1, n + 1) for j in range(i, n + 1)],
             *[f"^b({i})" for i in range(1, n + 1)]]
    path.write_text(
        f"lcl num ^a({n},{n}) ^b({n}) ^c\n^c == as_built_abc(1,1,32,^a,^b)\n"
        + "\n".join(f'wri Q"ABC{index} \'2d.15d\'" {term}' for index, term in enumerate(terms)) + "\n",
        encoding="ascii")
    output = _command(cv, f'in "{path}"')
    values = [float(value) for value in re.findall(r"(?m)^\s*ABC\d+\s+(-?[0-9.]+)\s*$", output)]
    if len(values) != len(terms):
        raise ValueError(f"AS_BUILT_ABC returned an incomplete table: {output[-600:]}")
    return {"nominal_variance": values[0], "upper_triangle": values[1:-n], "linear": values[-n:]}


def _tor(cv):
    command = "TOR; FUL Y; DCS N; PDD UNI; WBF B1 SEN; GO"
    output = _command(cv, command)
    rows = re.findall(r"(?m)^\s*([0-9.]+) PCT\.\s+([0-9.]+)", output)
    listing = _command(cv, "BUF LIS B1")
    sensitivity = []
    for row, surface in re.findall(r"(?m)^\s*(\d+):\s+\d+ DLN ([12])\b", listing):
        def cell(col, row=row):
            return cv.number(f"(BUF.NUM B1 I{row} J{col})")

        sensitivity.append({"surface": int(surface), "delta_n": cell(13), "nominal_rms_waves": cell(18),
                            "rms_change_waves": cell(19), "a": cell(26), "b": cell(27), "c": cell(28)})
    if len(sensitivity) != 2 or len(rows) != 4:
        raise ValueError("Incomplete CODE V TOR result")
    np.testing.assert_allclose([item["delta_n"] for item in sensitivity], [.001, .001], atol=1e-12)
    return {"command": command, "change_rms_waves_by_probability_percent": {k: float(v) for k, v in rows},
            "sensitivity": sensitivity}


def record(directory):
    """交替运行两个原生优化，分别保留 AUT 秒数、终点几何和 TOR 预测。"""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lens = zmx.parse(CASES / "sequential.zmx")
    system = OpticalSystem(lens)
    for item in system.items:
        surface = lens.surface(item.index)
        surface.thickness = item.thickness
        surface.solves.clear()
        surface.solve_radius = surface.solve_thickness = 0
    lens.wavelengths = [(system.wavelength, 1.)]
    lens.primary_wave = lens.num_waves = lens.num_fields = 1
    lens.fields, lens.vignetting = lens.fields[:1], lens.vignetting[:1]
    text = rtc_lens.dump(lens).replace("\nPWAV ", "\nWAVM 2 0.55 0\nPWAV ", 1)
    common = ["CCY S1..3 0", "THC S3 0", "MPP 1", "DER FDF IA"]
    samples = {"nominal": [], "sab": []}
    data = {"case": "sequential", "source": "CODE V 2026", "commands": common,
            "index_tolerances": list(DLN), "compensators": [], "probes": {}, "runs": {}}
    with TemporaryDirectory() as temporary, CodeV(Path(gettempdir()), 75) as cv:
        root = Path(temporary)
        path = root / "sequential.zmx"
        path.write_bytes(rtc_lens.BOM + text.encode("utf-16-le"))
        _command(cv, f'in "C:/CodeV/macro/zemaxos_to_cv.seq" "{path}"')
        geometry = [[cv.number(f"({key} S{i.index})") for key in ("CUY", "THI", "IND")]
                    for i in system.items[:-1]]
        np.testing.assert_allclose(geometry, [[i.surface.curvature, i.thickness, i.n_after]
                                              for i in system.items[:-1]], rtol=1e-9, atol=1e-9)
        data.update(surface_cuy_thi_ind=geometry, wavelength_nm=cv.number("(WL W1)"),
                    epd_mm=cv.number("(EPD)"))
        np.testing.assert_allclose([data["wavelength_nm"], data["epd_mm"]],
                                   [system.wavelength * 1000, lens.aperture_value], atol=1e-9)
        start = root / "start.len"
        _command(cv, ";".join([*common, f'SAV "{start}"']))
        probes = {**PROBES, **{name: (commands, 0, 1) for name, commands in FIELD_PROBES.items()}}
        for name, (commands, defocus, weight) in probes.items():
            setup = list(commands)
            if name in FIELD_PROBES:
                setup.append("YAN 5")
            if defocus:
                setup.append(f"THI S3 {geometry[-1][1] + defocus:.16g}")
            _command(cv, ";".join([f'RES "{start}"', *setup]))
            components, _ = _aut(cv, weight, 0)
            data["probes"][name] = {"commands": setup, "weight": weight, "sab_f": components["sab"]["end"],
                                    **_abc(cv, root / "abc.seq", len(commands))}
        for repeat in range(5):
            order = ("nominal", "sab") if repeat % 2 == 0 else ("sab", "nominal")
            for name in order:
                _command(cv, ";".join([f'RES "{start}"', *DLN, "DER FDF IA"]))
                result, elapsed = _aut(cv, None if name == "nominal" else 10, 50)
                samples[name].append(elapsed)
                geometry_end = [cv.number(f"(CUY S{i})") for i in (1, 2, 3)]
                distance = cv.number("(THI S3)")
                if repeat == 0:
                    data["runs"][name] = {**result, "curvature_per_mm": geometry_end,
                                          "image_distance_mm": distance, "efl_mm": cv.number("(EFL)"),
                                          "tor": _tor(cv)}
                else:
                    run = data["runs"][name]
                    np.testing.assert_allclose([*geometry_end, distance],
                                               [*run["curvature_per_mm"], run["image_distance_mm"]],
                                               rtol=1e-10, atol=1e-10)
    for name, seconds in samples.items():
        data["runs"][name].update(optimization_seconds=median(seconds), timed_runs_seconds=seconds)
    with TemporaryDirectory(dir=directory) as temporary:
        path = Path(temporary) / "codev_sequential.json"
        path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        path.replace(directory / path.name)
    return data


if __name__ == "__main__":
    record(Path(__file__).parent / "fixtures" / "rtc" / "desens")
