"""用 CODE V BSP 在 OpticStudio 聚焦变体的同一组像面坐标上交叉核对复场。"""

import io
import json
import math
import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from bench_codev import CodeV
from record_fiber_codev import _command
from record_rays import _save
from rtc import zmx
from rtc.analysis.pop_fiber import read_zbf

ROOT = Path(__file__).parent / "fixtures" / "rtc" / "pop"


def _prescription(lens, settings, launch_z):
    surfaces = lens.surfaces[1:]
    if (lens.units != "MM" or lens.aperture_type != "EPD" or lens.stop_index != 1
            or lens.fields[settings["field"] - 1][:2] != (0., 0.)
            or [s.type for s in surfaces] != ["STANDARD", "PARAXIAL", "STANDARD", "STANDARD"]
            or any(s.material or s.curvature or s.has_pose or s.aperture_code for s in surfaces)
            or surfaces[1].params.get(2) != 1):
        raise ValueError("expected the centered, rotationally symmetric POP focusing variant in air")
    entrance, powered, plane, _ = surfaces
    wavelength_nm = 1000 * lens.wavelengths[settings["wave"] - 1][0]
    epd, focal = lens.aperture_value, powered.params[1]
    commands = ["rdm;len", "dim m", f"wl {wavelength_nm:.15g}", "ref 1", "xob 0", "yob 0",
                f"epd {epd}", "pol n", "ca ape", f"so 0 {launch_z}", f"s 0 {entrance.thickness}",
                "sto", f"cir {epd / 2}", "s 0 0", "mod", f"mfl {focal}", f"med {epd}", "mfd 1",
                "mrd 1e5", f"s 0 {powered.thickness}", f"s 0 {plane.thickness}", "si 0 0", "go"]
    expected = {"(thi s0)": launch_z, "(thi s1)": entrance.thickness, "(thi s2)": 0.,
                "(thi s3)": powered.thickness, "(thi s4)": plane.thickness,
                "(epd)": epd, "(wl w1)": wavelength_nm, "(efl)": focal}
    return commands, expected


def _sequence(cv, name, commands):
    file = cv.directory / (name + ".seq")
    file.write_text("\n".join(commands) + "\n", encoding="ascii")
    return _command(cv, f'in "{file}"')


def _buffer(cv, buffer, axes):
    path = cv.directory / f"{buffer}.dat"
    _command(cv, f'buf exp {buffer} "{path}"')
    text = path.read_text(encoding="ascii")
    grid = re.search(r"Grid spacing:\s*([\d.eE+\-]+)\s+mm\s+([\d.eE+\-]+)", text)
    size = re.search(r"Array Size:\s*(\d+)\s+(\d+)", text)
    if not grid or not size:
        raise ValueError("BSP export is missing the grid geometry")
    if not np.allclose([float(grid[1]), float(grid[2])], [axes.dx, axes.dy], rtol=1e-5, atol=0):
        raise ValueError("BSP grid spacing differs from the POP image")
    ny, nx = axes.ex.shape
    if (int(size[1]), int(size[2])) != (nx, ny):
        raise ValueError("BSP grid dimensions differ from the POP image")
    rows = np.loadtxt(io.StringIO(text[size.end():]))
    if rows.shape != (ny, 2 * nx) or not np.isfinite(rows).all():
        raise ValueError("invalid BSP complex field buffer")
    return (rows[:, ::2] + 1j * rows[:, 1::2])[::-1]


def _numbers(ex, axes):
    ny, nx = ex.shape
    x = axes.x_min + np.arange(nx) * axes.dx
    y = axes.y_min + np.arange(ny) * axes.dy
    intensity = np.abs(ex) ** 2
    energy = intensity.sum()
    widths = []
    for coord, marginal in ((x, intensity.sum(axis=0)), (y, intensity.sum(axis=1))):
        center = coord @ marginal / energy
        widths.append(2 * math.sqrt((coord - center) ** 2 @ marginal / energy))
    return {"power_w": energy * axes.dx * axes.dy, "peak_w_per_mm2": intensity.max(),
            "second_moment_radius_mm": widths}


def _record(cv):
    reference = ROOT / "focusing"
    settings = json.loads((reference / "truth.json").read_text(encoding="utf8"))
    source = settings["surfaces"][0]
    final = settings["surfaces"][-1]
    if source["surface"] != 1 or final["surface"] != 4:
        raise ValueError("expected the measured surface-1 waist and surface-4 focus")
    axes = read_zbf(reference / final["zbf"], input_power=settings["input_power"])
    if axes.ey is not None or any(math.isfinite(r) for r in axes.reference_radii):
        raise ValueError("expected a scalar POP field on a plane reference at focus")
    launch_z = 10.
    model, expected = _prescription(zmx.parse(reference / "focusing.zmx"), settings, launch_z)
    _sequence(cv, "lens", model)
    measured = {key: cv.number(key) for key in expected}
    for key, value in expected.items():
        if not math.isclose(value, measured[key], rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError(f"CODE V prescription mismatch: {key} = {measured[key]}, expected {value}")
    ny, nx = axes.ex.shape
    x_width, y_width = (nx - 1) * axes.dx, (ny - 1) * axes.dy
    x_center, y_center = axes.x_min + x_width / 2, axes.y_min + y_width / 2
    wx, wy = settings["source_waists"]
    result = {"case": settings["case"], "opticstudio": settings["source"],
              "pop_field": f"../focusing/{final['zbf']}", "input_sequence": model, "import_check": measured,
              "grid_xy_mm": {"spacing": [axes.dx, axes.dy], "first_sample": [axes.x_min, axes.y_min]},
              "opticstudio_image": _numbers(axes.ex, axes), "measurements": []}
    for buffer_index, rings in enumerate([0, 1, 4, 8], 1):
        buffer = f"b{buffer_index}"
        commands = ["bsp", f"ifd 0 0 {launch_z} 0 0 1", f"wrx {wx}", f"wry {wy}", "rcx 0", "rcy 0",
                    f"inp {axes.input_power}", "int unn", f"nri {rings}", "gft si yes", f"wbf cmp si {buffer}",
                    f"gpx si {nx}", f"gpy si {ny}", f"gwx si {x_width:.16g}", f"gwy si {y_width:.16g}",
                    f"gox si {x_center:.16g}", f"goy si {y_center:.16g}", "go"]
        report = _sequence(cv, buffer, commands)
        version = re.search(r"CODE V PC\s+Version:\s*(\S+)", report)
        power = re.search(r"\(\s*\d+ x\s*\d+\s*\)\s+(\d+)\s+([\d.Ee+-]+)\*+", report)
        if not version or not power:
            raise ValueError("missing CODE V BSP reconstruction report")
        result["codev_version"] = version[1]
        ex = _buffer(cv, buffer, axes)
        inner = np.vdot(ex, axes.ex)
        field_error = np.linalg.norm(ex * (inner / abs(inner)) - axes.ex) / np.linalg.norm(axes.ex)
        pop_intensity = np.abs(axes.ex) ** 2
        irradiance_error = np.linalg.norm(np.abs(ex) ** 2 - pop_intensity) / np.linalg.norm(pop_intensity)
        row = {"commands": commands, "input_rings": rings, "contributing_beamlets": int(power[1]),
               "reported_power_w": float(power[2]), "image": _numbers(ex, axes),
               "relative_intensity_l2": irradiance_error, "relative_field_l2_after_piston": field_error,
               "normalized_overlap_squared": abs(inner / (np.linalg.norm(ex) * np.linalg.norm(axes.ex))) ** 2}
        if rings == 0:
            row["ex_real_imag_sqrt_w_per_mm"] = np.stack([ex.real, ex.imag], axis=-1).tolist()
        result["measurements"].append(row)
    return result


def record():
    folder = TemporaryDirectory(prefix="rtc-codev-pop-")
    try:
        with CodeV(Path(folder.name), 60) as cv:
            result = _record(cv)
    finally:
        for attempt in range(20):
            try:
                folder.cleanup()
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(.25)
    destination = ROOT / "codev" / "focusing.json"
    destination.parent.mkdir(exist_ok=True, parents=True)
    _save(destination, result)


if __name__ == "__main__":
    record()
