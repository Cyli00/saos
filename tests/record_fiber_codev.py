"""用 CODE V 的 CEF 交叉核对双光纤耦合，用 BEA 对照偏心面的高斯束椭圆。"""

import json
import math
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from bench_codev import CodeV
from record_rays import _save
from rtc import firstorder, zmx
from rtc.system import OpticalSystem
from rtc.trace import trace

ROOT = Path(__file__).parent / "fixtures" / "rtc" / "beams2"


def _reference(kind, name):
    data = json.loads((ROOT / kind / f"{name}.json").read_text(encoding="utf8"))
    lens = zmx.parse_text(data["zmx"])
    if (lens.units != "MM" or lens.aperture_type != "EPD" or lens.stop_index != 1
            or lens.fields[0][:2] != (0., 0.) or lens.catalogs != ["SCHOTT"]):
        raise ValueError("unsupported CODE V reference configuration")
    return data, OpticalSystem(lens)


def _command(cv, command):
    output = cv.command(command)
    if re.search(r"(?im)^\s*(?:错误|error)\s*:", output):
        raise ValueError(output)
    return output


def _lens(cv, system, object_distance, pupil):
    lens = system.lens
    commands = ["rdm;len", "dim m", f"wl {system.wavelength * 1000:.15g}", "ref 1", "xob 0", "yob 0",
                f"epd {lens.aperture_value}", f"pui {pupil:.15g}", "pux 1", "puy 1",
                "pol n", "ca ape", f"so 0 {object_distance}"]
    expected = {"(thi s0)": object_distance, "(epd)": lens.aperture_value, "(wl w1)": system.wavelength * 1000}
    for item in system.items[:-1]:
        s = item.surface
        if s.type != "STANDARD" or s.conic or not s.curvature or s.solves or s.aperture_code:
            raise ValueError(f"unsupported reference surface {s.index}")
        medium = f" {s.material.name.replace('-', '')}_SCHOTT" if s.material else ""
        commands.append(f"s {1 / s.curvature:.15g} {s.thickness:.15g}{medium}")
        if s.is_stop:
            commands.append("sto")
        if s.has_pose:
            if not s.before or not s.reverse_after or s.before.order or s.after:
                raise ValueError(f"unsupported decenter convention at surface {s.index}")
            dx, dy, tx, ty, tz = s.before.values()
            commands.append(f"xde {dx}; yde {dy}; ade {-tx}; bde {-ty}; cde {tz}; dar")
        expected[f"(thi s{s.index})"] = item.thickness
        expected[f"(cuy s{s.index})"] = s.curvature
        expected[f"(ind s{s.index} w1)"] = item.n_after
    commands.extend(["si 0 0", "go"])
    sequence = cv.directory / "input.seq"
    sequence.write_text("\n".join(commands) + "\n", encoding="ascii")
    _command(cv, f'in "{sequence}"')
    if not system.has_pose:
        expected["(efl)"] = firstorder.effl(system)
    measured = {key: cv.number(key) for key in expected}
    for key, value in measured.items():
        if not math.isclose(value, expected[key], abs_tol=1e-10, rel_tol=1e-9):
            raise ValueError(f"CODE V geometry mismatch: {key} = {value}, expected {expected[key]}")
    return {"input_sequence": commands, "import_check": measured}


def _fiber(cv):
    reference, system = _reference("fiber", "sequential_finite")
    lens = system.lens
    source_na = receiver_na = .02
    fast = {16 * 2**args[0]: value for args, value in reference["FICL"]
            if args[1:] == [lens.primary_wave, 1, 0, source_na, receiver_na, 0, 0]}
    if sorted(fast) != [32, 64, 128, 256]:
        raise ValueError("missing OpticStudio fast-coupling reference")
    object_distance = lens.surface(0).thickness
    angular_ratio = lens.aperture_value / (2 * object_distance * math.tan(math.asin(source_na)))
    edge_intensity = math.exp(-2 * angular_ratio**2)
    mode_radius = system.wavelength * .001 / (math.pi * receiver_na)
    data = _lens(cv, system, object_distance, edge_intensity)
    data.update(case=reference["case"], opticstudio=reference["source"], units="mm", source_na=source_na,
                receiver_na=receiver_na, edge_intensity=edge_intensity, receiver_mode_radius=mode_radius, measurements=[])
    for rays, opticstudio in sorted(fast.items()):
        command = f"cef; mpr gau {mode_radius:.15g}; tgr {2*rays}; nrd {rays}; go"
        output = _command(cv, command)
        version = re.search(r"CODE V PC\s+Version:\s*(\S+)", output)
        result = re.search(r"(?m)^\s*0\.00\s*\|\s*([\d.]+)", output)
        aperture = re.search(r"GAUSSIAN USED\s+0\.00\s+0\.00\s+[\d.]+\s+([\d.]+)", output)
        stop = re.search(r"SEMI-DIAMETER\s*=\s*([\d.]+)", output)
        if not all((version, result, aperture, stop)):
            raise ValueError(f"incomplete CEF report: {output}")
        cef = float(result[1])
        data.update(codev_version=version[1], reported_stop_semidiameter=float(stop[1]))
        data["measurements"].append({"pupil_n": rays, "command": command, "gaussian_used_percent": float(aperture[1]),
                                     "cef": cef, "ficl_fast": opticstudio, "cef_minus_ficl": cef - opticstudio})
    return data


def _skew(cv):
    reference, system = _reference("skew", "sequential_reverse")
    distance, waist = 10., .05
    rayleigh = math.pi * waist**2 / (.001 * system.wavelength)
    radius = waist * math.hypot(1., distance / rayleigh)
    curvature_radius = distance + rayleigh**2 / distance
    data = _lens(cv, system, distance, 1.)
    command = f"bea; wrx {radius:.16g}; rcx {curvature_radius:.16g}; go"
    version = re.search(r"CODE V PC\s+Version:\s*(\S+)", _command(cv, command))
    if not version:
        raise ValueError("missing BEA report")
    values = [radius, radius, curvature_radius, curvature_radius, 0.]
    _command(cv, "gbl num ^input_beam(5)")
    for i, v in enumerate(values, 1):
        _command(cv, f"^input_beam({i}) == {v:.16g}")
    sizes = {(a[1], a[-1]): v[reference["columns"].index("GBSS")] for a, v in reference["rows"]
             if a[0] == 1 and a[2:5] == [0, 1, 0.]}
    data.update(case=reference["case"], codev_version=version[1], opticstudio=reference["source"], units="mm",
                waist_radius=waist, bea=command, gaussbeam_input=values, measurements=[])
    ray = trace(system, 0., 0.)
    for k, item in enumerate(system.items):
        s = item.index
        result = {key: cv.number(f'gaussbeam({s},1,1,1,^input_beam,"{key}")')
                  for key in ("bsdx", "bsdy", "bang", "surx", "sury")}
        for key, xy in (("surx", ray.x), ("sury", ray.y)):
            if abs(result[key] - xy[0, k]) > 1e-10:
                raise ValueError(f"chief ray mismatch at surface {s}")
        c, t = math.cos(math.radians(result["bang"])), math.sin(math.radians(result["bang"]))
        a, b = result["bsdx"], result["bsdy"]
        projected = [math.hypot(a*c, b*t), math.hypot(a*t, b*c)]
        gbss = [sizes[s, -waist], sizes[s, waist]]
        data["measurements"].append({"surface": s, "gaussbeam": result, "gbss_xy": gbss, "bea_projected_xy": projected,
                                     "projected_minus_gbss": [v - w for v, w in zip(projected, gbss, strict=True)]})
    return data


def record():
    folder = TemporaryDirectory(prefix="rtc-codev-beams-")
    try:
        with CodeV(Path(folder.name), 60) as cv:
            results = [_fiber(cv), _skew(cv)]
    finally:
        for attempt in range(20):
            try:
                folder.cleanup()
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.25)
    destination = ROOT / "codev"
    destination.mkdir(exist_ok=True, parents=True)
    for data in results:
        _save(destination / (data["case"] + ".json"), data)


if __name__ == "__main__":
    record()
