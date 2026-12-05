"""rtc 实例（SAOS_BACKEND=rtc）的镜头：处方 → rtc 镜头，rtc 镜头 → .zmx，以及 OpticStudio 会替用户重算的量
（边缘光线高度求解、自动半口径）。
Lenses of the rtc instance: prescription → rtc lens, rtc lens → .zmx, and what OpticStudio recomputes for the user
(marginal-ray-height solves, automatic semi-diameters).

.zmx 只写 OpticStudio 24.1 存盘样本里的格式（含 tests/fixtures/cases/truth.json 的 zmx 字段）。
拾取、F 数求解、膜层等未建模的处方项报 BACKEND_UNSUPPORTED。
蜘蛛、椭圆和矩形遮挡仅供 experimental=True 的底层候选入口，后端准入另行检查。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from saos.protocol import ErrorCode, SaosError

# 处方面型（小写去分隔符）→ .zmx 的 TYPE
TYPES = {
    "standard": "STANDARD",
    "paraxial": "PARAXIAL",
    "evenaspheric": "EVENASPH",
    "evenasphere": "EVENASPH",
    "biconic": "BICONICX",
    "toroidal": "TOROIDAL",
    "coordinatebreak": "COORDBRK",
}
SURFACE_TYPES = {
    "ALTERNAT": "AlternateEven",
    "ALTERNAO": "AlternateOdd",
    "ODDASPHE": "OddAsphere",
    "XASPHERE": "ExtendedAsphere",
    "XOSPHERE": "ExtendedOddAsphere",
    "XPOLYNOM": "ExtendedPolynomial",
    "TILTSURF": "Tilted",
    "QED_TYPE": "QTypeAsphere",
    "SUPERCON": "Superconic",
    "IRREGULA": "Irregular",
    "CONJUGAT": "Conjugate",
    "BICONICZ": "BiconicZernike",
    "TOROIDAL": "Toroidal",
    "FZERNSAG": "ZernikeFringeSag",
    "SZERNSAG": "ZernikeStandardSag",
    "AZERNSAG": "AnnularZernikeSag",
    "CHEBYSHV": "ChebyShv",
    "QFREEFORM": "QTypeFreeform",
    "OFFAXISCF": "OffAxisConicFreeform",
    "PARAX_XY": "ParaxialXY",
    "BINARY_1": "Binary1",
    "BINARY_2": "Binary2",
    "DGRATING": "DiffractionGrating",
    "FRESNELS": "Fresnel",
    "RGRATING": "RadialGrating",
    "TOROGRAT": "ToroidalGrat",
    "ELLIGRAT": "EllipticalGrating1",
    "ELLIGRA2": "EllipticalGrating2",
    "VARLSGRT": "VariableLineSpaceGrating",
    "FZERNPHA": "ZernikeFringePhase",
    "SZERNPHA": "ZernikeStandardPhase",
    "AZERNPHA": "ZernikeAnnularPhase",
    "HOLOGRM1": "Hologram1",
    "HOLOGRM2": "Hologram2",
}
PARAM_DEFAULTS = {kind: {13: 0.0, 14: 100.0} for kind in ("XASPHERE", "XOSPHERE", "XPOLYNOM")}
PARAM_DEFAULTS["QED_TYPE"] = {13: 0.0, 14: 2.0, 15: 1.0}
PARAM_DEFAULTS.update(
    {
        "CONJUGAT": {3: -100.0, 6: -100.0},
        "SUPERCON": {13: 1.0},
        "FZERNSAG": {0: 1.0, 14: 100.0},
        "SZERNSAG": {0: 1.0, 14: 100.0},
        "AZERNSAG": {0: 1.0, 15: 100.0},
    }
)
for kind in ("BINARY_1", "BINARY_2", "FZERNPHA", "SZERNPHA", "AZERNPHA"):
    PARAM_DEFAULTS[kind] = {0: 1.0, 14: 100.0}
PARAM_DEFAULTS["AZERNPHA"][2] = 0.5
PARAM_DEFAULTS["BICONICZ"] = {4: 1.0}
PARAM_DEFAULTS["TOROIDAL"] = {14: 100.0}
PARAM_DEFAULTS["RGRATING"] = {0: 1.0, 14: 100.0}
PARAM_DEFAULTS["VARLSGRT"] = {2: 1000.0}
for kind in ("ELLIGRAT", "ELLIGRA2"):
    PARAM_DEFAULTS[kind] = {14: 100.0}
PARAM_DEFAULTS["QFREEFORM"] = {4: 5.0}
PARAM_DEFAULTS["OFFAXISCF"] = {15: 100.0}
PARAM_DEFAULTS["CHEBYSHV"] = {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0}
PARAM_DEFAULTS["DGRATING"] = {2: 1.0}
for kind in ("HOLOGRM1", "HOLOGRM2"):
    PARAM_DEFAULTS[kind] = {3: -100.0, 6: -100.0, 7: 0.5876, 8: 1.0}
TYPES.update({name.lower(): kind for kind, name in SURFACE_TYPES.items()})
PLANE_TYPES = ("PARAXIAL", "PARAX_XY", "TILTSURF", "CONJUGAT", "POLYNOMI", "VARLSGRT")
NO_CONIC_TYPES = (*PLANE_TYPES, "CHEBYSHV", "ELLIGRAT", "ELLIGRA2")
APERTURES = {"entrance_pupil_diameter": "EPD", "image_f_number": "FNO", "object_na": "OBNA", "float_by_stop": "FLOA"}
FIELD_TYPES = {"angle": ("ANGLE", 0), "object_height": ("OP1", 1)}
AIMING = {"off": 0, "paraxial": 1, "real": 2}
# 处方面孔径 → (.zmx 行名, 类型码)：只收有 OpticStudio 24.1 存盘样本的类型，列序与 rtc.zmx 的解析一致
SURFACE_APERTURES = {"circular": ("CLAP", 1), "circular_obscuration": ("OBSC", 2), "spider": ("SPID", 3),
                     "rectangular": ("SQAP", 4), "rectangular_obscuration": ("SQOB", 5),
                     "elliptical": ("ELAP", 6), "elliptical_obscuration": ("ELOB", 7)}
# 类型码 → .zmx 行名（写回用）
APERTURE_LINES_BY_CODE = {code: line for line, code in SURFACE_APERTURES.values()} | {10: "FLAP"}
# 自动半口径：每个视场、每个波长沿光瞳边缘取这么多条光线
RIM_RAYS = 16
NON_ROTATIONAL_TYPES = ("BICONIC", "BICONICX", "BICONICZ", "TOROIDAL", "TILTSURF", "XPOLYNOM", "IRREGULA", "CONJUGAT",
                        "FZERNSAG", "SZERNSAG", "AZERNSAG", "PARAX_XY", "TOROGRAT", "ELLIGRAT", "ELLIGRA2", "VARLSGRT", "CHEBYSHV", "QFREEFORM", "OFFAXISCF", "BINARY_1", "DGRATING", "FZERNPHA",
                        "SZERNPHA", "AZERNPHA", "HOLOGRM1", "HOLOGRM2")
# 处方 configurations 里 rtc 接受的操作数；视场、波长等逐结构变化还没有接入内核
PRESCRIPTION_ROWS = frozenset({"THIC", "CRVT", "CONN", "PRAM", "SDIA", "MCSD", "GLSS", "TEMP", "PRES"})
# UTF-16LE 的字节序标记
BOM = bytes((0xFF, 0xFE))


def unsupported(message: str, problems: list[str] | None = None) -> SaosError:
    return SaosError(ErrorCode.BACKEND_UNSUPPORTED, message, {"problems": problems} if problems else None)


def _type_key(name: str) -> str:
    return name.replace(" ", "").replace("_", "").replace("-", "").lower()


def _material(value: Any):
    from rtc.material.types import Catalog, Mirror, Model

    if value in (None, ""):
        return None
    if isinstance(value, dict):
        m = value["model"]
        return Model(float(m["nd"]), float(m["vd"]), float(m.get("dpgf", 0.0)))
    if str(value).upper() == "MIRROR":
        return Mirror()
    return Catalog(str(value).upper())


def from_prescription(p: dict[str, Any], *, experimental: bool = False):
    """规范化处方（saos.prescription.normalize）→ rtc.zmx.Lens；rtc 复现不了或 .zmx 写不出的项一次全部列出。
    A normalized prescription → rtc.zmx.Lens; everything rtc cannot reproduce or write is listed at once."""
    from rtc import zmx
    from rtc.material.types import Environment

    if p.get("mode") == "non_sequential":
        raise unsupported("rtc traces sequential systems only; use an OpticStudio instance for non-sequential systems")
    problems: list[str] = []
    if p["units"] != "mm":
        problems.append(f"units {p['units']} (rtc works in mm)")
    aperture = APERTURES.get(p["aperture"]["type"])
    if aperture is None:
        problems.append(f"aperture {p['aperture']['type']} (rtc has entrance_pupil_diameter, image_f_number, object_na and float_by_stop)")
    elif aperture == "FNO" and math.isfinite(float(p["object"]["thickness"])):
        problems.append("aperture image_f_number with a finite object distance (rtc models image_f_number with the object at infinity)")
    field = FIELD_TYPES.get(p["fields"]["type"])
    if field is None:
        problems.append(f"fields.type {p['fields']['type']} (rtc has angle and object_height)")
    options = p.get("ray_aiming_options") or {}
    if set(options) - {"cache"}:
        problems.append("ray_aiming_options (only the cache setting is supported)")
    for key in ("afocal", "apodization", "polarization", "coating_file"):
        # 写了就算：afocal: true 归一化成 {}，按真值判断会漏过去
        if p.get(key) is not None:
            problems.append(f"{key} (not reproduced or written by rtc)")
    if p.get("telecentric_object"):
        problems.append("telecentric_object")
    if p.get("nsc"):
        problems.append("nsc settings")
    if p["object"]["material"]:
        problems.append("object space material (rtc assumes air in object space)")
    for row in p.get("configurations") or []:
        if row["operand"] not in PRESCRIPTION_ROWS:
            problems.append(f"configuration operand {row['operand']} (rtc has {sorted(PRESCRIPTION_ROWS)})")

    lens = zmx.Lens(path="", name=p.get("title", ""), units="MM")
    lens.raw["MODE"] = "MODE SEQ"
    lens.raw["VERS"] = "VERS 231205 0 20120530 20120530"
    lens.raw["GCAT"] = "GCAT " + " ".join(p["catalogs"]) + " "
    env = p["environment"]
    lens.environment = Environment(float(env["temperature"]), float(env["pressure"]), bool(env["adjust_index"]))
    lens.raw["ENVD"] = f"ENVD {env['temperature']:.12g} {env['pressure']:.12g} {1 if env['adjust_index'] else 0}"
    lens.aperture_type, lens.aperture_value = aperture or "EPD", float(p["aperture"]["value"] or 0.0)
    f = p["fields"]
    lens.field_type = field[0] if field else "ANGLE"
    lens.field_normalization = f["normalization"]
    lens.fields = [(float(x), float(y), float(w)) for x, y, w in zip(f["x"], f["y"], f["weights"])]
    lens.num_fields = len(lens.fields)
    vig = f.get("vignetting")
    lens.vignetting = ([tuple(float(vig[k][i]) for k in ("vdx", "vdy", "vcx", "vcy", "van"))
                        for i in range(lens.num_fields)]
                       if vig else [(0.0, 0.0, 0.0, 0.0, 0.0)] * lens.num_fields)
    w = p["wavelengths"]
    lens.wavelengths = [(float(um), float(wt)) for um, wt in zip(w["um"], w["weights"])]
    lens.num_waves = len(lens.wavelengths)
    lens.primary_wave = int(w["primary"])
    lens.ray_aiming = AIMING[p["ray_aiming"]]
    lens.aiming_cache = options.get("cache", True)

    obj = zmx.Surface(index=0, thickness=float(p["object"]["thickness"]), comment=p["object"]["comment"])
    lens.surfaces.append(obj)
    rows = list(p["surfaces"]) + [{**(p.get("image") or {"type": "standard", "radius": math.inf}), "image": True}]
    for k, s in enumerate(rows, start=1):
        ap = s.get("aperture") or {}
        if not experimental and ap.get("type") in ("spider", "elliptical", "elliptical_obscuration", "rectangular_obscuration"):
            problems.append(f"surface {k} aperture {ap['type']} (not reconciled with OpticStudio)")
        try:
            lens.surfaces.append(_surface(k, s))
        except SaosError as exc:
            problems.append(exc.message)
    lens.raw["GLRS"] = f"GLRS {len(p['surfaces'])} 0"
    if lens.aperture_type == "FLOA":
        # Float By Stop Size 仅定义系统入瞳；显式 FLAP 才挡光，半口径自身不裁剪。
        stop = next((s for s in lens.surfaces if s.is_stop), None)
        if stop is None:
            problems.append("aperture float_by_stop needs a surface marked stop")
        elif not stop.semi_diameter:
            problems.append(f"aperture float_by_stop needs a semi_diameter on the stop surface {stop.index}")
    if problems:
        raise unsupported("rtc cannot build this prescription: " + "; ".join(problems), problems)
    configs = p.get("configurations") or []
    if configs:
        lens.num_configs = len(configs[0]["values"])
        for row in configs:
            params = [int(v) for v in row["params"]]
            surface = params[0] if row["operand"] not in ("TEMP", "PRES") and params else 0
            par = params[1] if row["operand"] == "PRAM" and len(params) > 1 else 0
            code = 1 if row.get("vary") else 0
            for c, value in enumerate(row["values"], start=1):
                text = str(value).upper() if row["operand"] == "GLSS" else ""
                lens.mce.append(zmx.MCEOperand(op=row["operand"], surface=surface, config=c, value=float("nan") if text else float(value), text=text,
                                               edited=True, solve=[code, par, 0, 1, 1, 0.0 if text else 1.0, 0.0, 0, float("nan"), 0]))
    return lens


def _surface(k: int, s: dict[str, Any]):
    from rtc import zmx

    where = f"surface {k}" if not s.get("image") else "image"
    kind = TYPES.get(_type_key(s["type"]))
    if kind is None:
        raise unsupported(f"{where} type {s['type']} (rtc builds {sorted(set(TYPES.values()))})")
    for key in ("coating", "objects"):
        if s.get(key):
            raise unsupported(f"{where} {key}")
    out = zmx.Surface(index=k, type=kind, comment=s.get("comment", ""))
    out.params.update(PARAM_DEFAULTS.get(kind, {}))
    transform = s.get("decenter_tilt") or {}
    for side, spec in transform.items():
        if spec == "reverse":
            out.reverse_after = True
        elif spec:
            setattr(out, side, zmx.TiltDecenter(*(spec[key] for key in zmx.TILT_FIELDS),
                                                order=int(spec["order"] == "tilt_decenter")))
    radius = s.get("radius", math.inf)
    out.curvature = 0.0 if math.isinf(radius) or radius == 0 else 1.0 / float(radius)
    out.conic = float(s.get("conic", 0.0))
    if kind in PLANE_TYPES:
        out.curvature = 0.
    if kind in NO_CONIC_TYPES:
        out.conic = 0.
    out.thickness = float(s.get("thickness", 0.0))
    out.is_stop = bool(s.get("stop"))
    if "material" in s:
        out.material = _material(s["material"])
    if kind == "PARAXIAL":
        out.params[1] = float(s["focal_length"])
        out.params[2] = float(s.get("opd_mode", 1))
    for key, value in (s.get("params") or {}).items():
        if not str(key).lower().startswith("par") or not str(key)[3:].isdigit():
            raise unsupported(f"{where} parameter {key!r}: give rtc surface parameters by Par column number (par<N>)")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise unsupported(f"{where} {key}: rtc takes numeric surface parameters only")
        out.params[int(str(key)[3:])] = float(value)
    if s.get("semi_diameter") is not None:
        out.semi_diameter, out.semi_fixed = float(s["semi_diameter"]), True
    if s.get("mech_semi_diameter") is not None:
        out.mech_semi_diameter, out.mech_fixed = float(s["mech_semi_diameter"]), True
    ap = s.get("aperture")
    if ap:
        entry = SURFACE_APERTURES.get(ap["type"])
        if entry is None:
            raise unsupported(f"{where} aperture {ap['type']} (rtc writes {sorted(SURFACE_APERTURES)})")
        out.aperture_code = entry[1]
        if ap["type"].startswith("circular"):
            out.ap_min, out.ap_max = float(ap["min"]), float(ap["max"])
        elif ap["type"] == "spider":
            out.ap_min, out.ap_max = float(ap["width"]), float(ap["arms"])
        else:
            out.ap_min, out.ap_max = float(ap["x_half"]), float(ap["y_half"])
        out.ap_dx, out.ap_dy = float(ap["x_decenter"]), float(ap["y_decenter"])
    for column, solve in (s.get("solves") or {}).items():
        if solve["type"] == "variable" and column == "radius":
            out.solve_radius = 1
        elif solve["type"] == "variable" and column == "conic":
            out.raw["VCON"] = "VCON"
        elif solve["type"] == "variable" and column == "thickness":
            out.raw["VDSZ"] = "VDSZ 0 0"
        elif solve["type"] == "variable" and column.startswith("par"):
            out.variable_params.add(int(column[3:]))
        elif solve["type"] == "marginal_ray_height" and float(solve.get("zone", 0.0)) == 0.0:
            out.raw["MAZH"] = f"MAZH {float(solve['height']):.17g} 0"
        else:
            raise unsupported(f"{where} {column} solve {solve['type']} (rtc recomputes paraxial marginal ray height solves only)")
    return out


# ---- OpticStudio 会重算的量

def marginal_height_solves(lens) -> list[tuple[int, float]]:
    """镜头里的边缘光线高度求解：[(面号, 目标高度)]，只认瞳带 0（近轴边缘光线）。"""
    out = []
    for s in lens.surfaces:
        raw = s.raw.get("MAZH")
        if raw:
            parts = raw.split()
            if len(parts) > 2 and float(parts[2]) != 0.0:
                raise unsupported(f"surface {s.index} marginal ray height solve at pupil zone {parts[2]} (rtc solves zone 0 only)")
            out.append((s.index, float(parts[1])))
    return out


def paraxial_marginal(system) -> list[tuple[float, float, float]]:
    """主波长的近轴边缘光线逐面 (y, u_前, u_后)；物在无穷远时从入瞳边缘平行入射，有限物距时从物面中心射向入瞳边缘。
    The primary-wavelength paraxial marginal ray per surface: parallel at the pupil edge, or from the object centre."""
    r = float(system.pupil_radius())
    if not system.finite_object:
        return system._paraxial(r, 0.0)
    z_ep, _ = system.entrance_pupil()
    u = r / (z_ep + system.object_thickness)
    return system._paraxial(u * system.object_thickness, u)


def solve_thickness(rows, k: int, height: float) -> float | None:
    """第 k 项（items 下标）之后的厚度，使近轴边缘光线在下一面的高度为 height；光线与轴平行时无解。"""
    y, _, u = rows[k]
    return None if u == 0.0 else (height - y) / u


def auto_semi_diameters(system, lens, config: int, waves: int, trace, *, experimental: bool = False) -> dict[int, float]:
    """自动半口径：各视场、各波长沿光瞳边缘的光线在每面的最大径向高度（OpticStudio 自动半口径的口径定义，未与它对账）。
    trace(wave, hx, hy, px, py) → rtc RayBlock。
    Automatic semi-diameters: the largest radial height of the pupil-rim rays of every field and wavelength."""
    if experimental or system.has_pose:
        return _adaptive_semi_diameters(system, lens, waves, trace)
    sx, sy = system._field_scale()
    angles = np.linspace(0.0, 2.0 * np.pi, RIM_RAYS, endpoint=False)
    px, py = np.cos(angles), np.sin(angles)
    hx = np.repeat([x / sx if sx else 0.0 for x, _, _ in lens.fields], RIM_RAYS)
    hy = np.repeat([y / sy if sy else 0.0 for _, y, _ in lens.fields], RIM_RAYS)
    px, py = np.tile(px, len(lens.fields)), np.tile(py, len(lens.fields))
    best: dict[int, float] = {}
    for w in range(1, waves + 1):
        block = trace(w, hx, hy, px, py)
        ok = block.error == 0
        if not ok.any():
            continue
        radius = np.fmax.reduce(np.hypot(block.x[ok], block.y[ok]), axis=0)
        for index, r in zip(block.surface_index, radius.tolist()):
            if math.isfinite(r):
                best[index] = max(best.get(index, 0.0), r)
    return best


def _widen_to_rim(local, trace, wave: int, hx: float, hy: float, px, py) -> None:
    """用这些光瞳方向的光线加宽 local（各面径向高度）；追迹失败的光线缩小光瞳重试。"""
    for retry in range(20):
        scale = 1.0 - 0.05 * retry
        block = trace(wave, np.full(px.size, hx), np.full(px.size, hy), scale * px, scale * py)
        for k, index in enumerate(block.surface_index):
            # 后面的面失败不能抹掉前面已经到达的交点；失败面及其后不计。
            ok = (block.error == 0) | (np.abs(block.error) > index)
            radius = np.hypot(block.x[:, k], block.y[:, k])
            valid = ok & np.isfinite(radius)
            if valid.any():
                local[k] = max(local[k], float(radius[valid].max()))
        failed = block.error != 0
        if not failed.any():
            return
        px, py = px[failed], py[failed]


def _adaptive_semi_diameters(system, lens, waves: int, trace) -> dict[int, float]:
    """按 SDMA 的采样与余量求半口径；非同轴镜头默认使用。
    倾斜或偏心时从视场子午方向开始，嵌套采样至 128 个方向，比较各视场和波长累计的最大局部径向高度。

    旋转对称系统只沿 ±视场方向取边缘光线（轴上视场取 ±y）：truth.json 的 34 个旋转对称变体逐面相差不超过 3.4e-10 mm，
    带渐晕因子时也成立。非旋转对称面型没有对上（reflective_biconic、reflective_toroidal 的面 5），
    暂用嵌套方位角采样，快速模式从 32 个方向开始检查相对增长 1e-4，最多累计 256 个方向。
    追迹失败的光线按 0.05 的光瞳步长缩小，最多 19 次；各面在失败前的交点仍有效。
    面孔径不影响自动半口径：iris 带 6 mm 圆孔时面 1 报 7.221506，与去掉所有面孔径的 iris_no_apertures 逐面相同。
    """
    parts = lens.raw.get("SDMA", "SDMA 0 1 0").split()[1:]
    if len(parts) != 3:
        raise ValueError("SDMA 应包含百分比、快速模式开关、毫米余量三列")
    percent, fast, margin = map(float, parts)
    if not all(math.isfinite(x) for x in (percent, fast, margin)) or fast not in (0.0, 1.0):
        raise ValueError("SDMA 余量必须有限，快速模式开关须为 0 或 1")
    sx, sy = system._field_scale()
    rotational = not system.has_pose and not any(s.type.upper() in NON_ROTATIONAL_TYPES for s in lens.surfaces)
    best = np.zeros(len(system.items))
    for x, y, _ in lens.fields:
        hx, hy = x / sx if sx else 0.0, y / sy if sy else 0.0
        for wave in range(1, waves + 1):
            local = np.zeros_like(best)
            if system.has_pose:
                local = best
                base = math.atan2(y, x) if x or y else np.pi / 2
                for count in (1, 2, 4, 8, 16, 32, 64, 128):
                    previous = local.copy()
                    angles = np.array([base]) if count == 1 else base + np.arange(1, count, 2) * (2 * np.pi / count)
                    _widen_to_rim(local, trace, wave, hx, hy, np.cos(angles), np.sin(angles))
                    if fast and count >= 2 and np.all(local <= previous * 1.0001):
                        break
            elif rotational:
                length = math.hypot(hx, hy)
                ux, uy = (hx / length, hy / length) if length else (0.0, 1.0)
                _widen_to_rim(local, trace, wave, hx, hy, np.array([ux, -ux]), np.array([uy, -uy]))
            else:
                for count in (2, 4, 8, 16, 32, 64, 128, 256):
                    previous = local.copy()
                    angles = np.array([0.0, np.pi]) if count == 2 else np.arange(1, count, 2) * (2 * np.pi / count)
                    _widen_to_rim(local, trace, wave, hx, hy, np.cos(angles), np.sin(angles))
                    if fast and count >= 32 and np.all(local <= previous * 1.0001):
                        break
            best = np.maximum(best, local)
    out = {}
    for it, radius in zip(system.items, best):
        if it.type == "COORDBRK":
            out[it.index] = 0.0
        elif it.surface.semi_fixed:
            out[it.index] = it.semi
        elif not it.is_stop and not it.is_image:
            out[it.index] = float(radius) * (1.0 + 0.01 * abs(percent)) + abs(margin)
        else:
            out[it.index] = float(radius)
    return out


# ---- .zmx ----

# dump 自己生成的文件头行；其余文件头行（偏振 POLS、膜层文件 COFN、玻璃替换模板 GSTD…）rtc 不建模，从读入的文件原样带过去
GENERATED_HEADER = frozenset({"VERS", "MODE", "NAME", "UNIT", "ENPD", "OBNA", "FLOA", "FNUM", "ENVD", "GCAT", "RAIM", "FTYP",
                              "XFLN", "YFLN", "FWGN", "VDXN", "VDYN", "VCXN", "VCYN", "VANN", "WAVM", "PWAV", "XFLD",
                              "YFLD", "GLRS", "PICB"})
# 面块里 rtc 不建模、但 OpticStudio 存盘总会写的显示类行：原样带过去
SURFACE_PASSTHROUGH = ("TCED", "HIDE", "MIRR", "SLAB", "POPS", "FIMP", "SSID")
# 面块里 rtc 建模并自己写出的行
SURFACE_MODELLED = frozenset({"VDSZ", "VCON", "MAZH", "CLAP", "FLAP", "OBSC", "SQAP", "SQOB", "ELAP", "ELOB", "SPID", "OBDC"})


def carried_lines(text: str) -> dict[str, list[str]]:
    """读入的 .zmx 里 dump 不生成、要原样带过去的行：第一个 SURF 之前的文件头行，和公差行（TOL，在评价函数之后）。
    Lines of a read .zmx that dump does not generate and carries over: header lines before the first SURF and TOL rows."""
    header, tail = [], []
    seen_surface = False
    for line in text.lstrip("﻿").splitlines():
        if not line.strip() or line[:1].isspace():
            continue
        key = line.split()[0].upper()
        if key == "SURF":
            seen_surface = True
        elif not seen_surface and key not in GENERATED_HEADER:
            header.append(line.strip())
        elif seen_surface and key == "TOL":
            tail.append(line.strip())
    return {"header": header, "tail": tail}


# OpticStudio 缺省存盘写的膜层文件；换了名字就是 rtc 不应用的膜层
DEFAULT_COATING_FILE = "COATING.DAT"
# 读取器不认、但 OpticStudio 每次存盘都写的文件头行（EERA 见于仓库 836 份 .zmx 中的 738 份，NOTE 是备注），不影响任何计算
SAVED_INERT_HEADER = frozenset({"EERA", "NOTE"})


def unread_settings(carried: dict[str, list[str]] | None) -> list[str]:
    """这份镜头偏离 OpticStudio 缺省、rtc 原样带回却从不应用的设置。POLS 不是非偏振（缺省存盘第一个数为 1）报
    polarization；COFN 行写的不是 COATING.DAT 报 coating_file；其余读取器和 SAVED_INERT_HEADER 都不认识的文件头行报
    "header line KEY"：rtc 分不出它是哪项设置（非均匀切趾应落在这里，但还没有带切趾的 OpticStudio 存盘样本核对过）。
    Settings this lens sets away from OpticStudio's defaults that rtc carries over and never applies.

    polarization when POLS is not unpolarized (first number 1 in a default save), coating_file when a COFN line names a
    file other than COATING.DAT. Any other carried header line whose keyword neither the .zmx reader nor
    SAVED_INERT_HEADER knows comes back as "header line KEY": rtc cannot tell which setting it holds (apodization other
    than uniform is expected here, but no OpticStudio save with one has been checked yet)."""
    from rtc import zmx

    out: list[str] = []
    for line in (carried or {}).get("header", []):
        key, *values = line.split()
        key = key.upper()
        if key == "POLS":
            if values[:1] != ["1"]:
                out.append("polarization")
        elif key == "COFN":
            files = [v.strip('"') for v in values if v != "QF"]
            if files[:1] != [DEFAULT_COATING_FILE]:
                out.append("coating_file")
        elif key not in zmx.HEADER_KEYS and key not in SAVED_INERT_HEADER:
            out.append(f"header line {key}")
    return sorted(set(out))


def unknown_surface_lines(lens) -> list[str]:
    """面块里 rtc 没见过、也不建模的行（拾取等求解、膜层…）：照算或丢掉都会让存盘的镜头与 rtc 算的不同，交给调用方拒绝。
    Surface lines rtc has neither seen nor models (pickups and other solves, coatings, …); the caller refuses them."""
    known = SURFACE_MODELLED | set(SURFACE_PASSTHROUGH)
    return [f"surface {s.index}: {s.raw[key]}" for s in lens.surfaces for key in s.raw if key not in known]


def _num(v: float) -> str:
    if math.isinf(v):
        return "INFINITY" if v > 0 else "-INFINITY"
    return repr(float(v))


def dump(lens, title: str | None = None, carried: dict[str, list[str]] | None = None) -> str:
    """rtc 镜头 → .zmx 文本（OpticStudio 24.1 存盘的行格式）。只写 rtc 镜头模型里的量和 carried（carried_lines 的结果）里原样
    带过去的行，其余行由 OpticStudio 打开时取默认值。
    An rtc lens → .zmx text in the line format OpticStudio 24.1 saves: what the rtc lens model holds plus the lines in
    carried (from carried_lines); OpticStudio takes defaults for the rest."""
    from rtc.material.types import Catalog, Mirror, Model
    from rtc.zmx import TiltDecenter

    lines = ["VERS 231205 0 20120530 20120530", "MODE SEQ", f"NAME {title if title is not None else lens.name}", "UNIT MM X W X CM MR CPMM"]
    if lens.aperture_type == "OBNA":
        lines.append(f"OBNA {_num(lens.aperture_value)} 0")
    elif lens.aperture_type == "FNO":
        lines.append(f"FNUM {_num(lens.aperture_value)} 0")
    elif lens.aperture_type == "FLOA":
        lines.append("FLOA")
    else:
        lines.append(f"ENPD {_num(lens.aperture_value)}")
    env = lens.environment
    lines.append(f"ENVD {env.temperature:.12g} {env.pressure:.12g} {1 if env.adjust else 0}")
    lines.append(lens.raw.get("GLRS", "GLRS 1 0"))
    lines.append(lens.raw.get("PICB", "PICB 1"))
    lines.append("GCAT " + " ".join(lens.catalogs) + " ")
    aiming = lens.raw.get("RAIM", "RAIM 0 0 1 1 0 0 0 0 0 1").split()
    if len(aiming) < 5:
        aiming = ["RAIM", "0", "0", "1", "1", "0", "0", "0", "0", "0", "1"]
    aiming[2], aiming[4] = str(lens.ray_aiming), str(int(lens.aiming_cache))
    lines.append(" ".join(aiming))
    nf, nw = len(lens.fields), len(lens.active_wavelengths)
    ftype = 1 if lens.field_type == "OP1" else 0
    norm = 1 if lens.field_normalization == "rectangular" else 0
    lines.append(f"FTYP {ftype} 0 {nf} {nw} {norm} 0 0 {nf}")
    lines.append("XFLN " + " ".join(_num(x) for x, _, _ in lens.fields))
    lines.append("YFLN " + " ".join(_num(y) for _, y, _ in lens.fields))
    lines.append("FWGN " + " ".join(_num(w) for _, _, w in lens.fields))
    vig = lens.vignetting or [(0.0,) * 5] * len(lens.fields)
    for key, values in zip(("VDXN", "VDYN", "VCXN", "VCYN", "VANN"), zip(*vig)):
        lines.append(f"{key} " + " ".join(_num(v) for v in values))
    for k, (um, weight) in enumerate(lens.active_wavelengths, start=1):
        lines.append(f"WAVM {k} {_num(um)} {_num(weight)}")
    lines.append(f"PWAV {int(lens.primary_wave)}")
    lines.extend((carried or {}).get("header", []))
    for s in sorted(lens.surfaces, key=lambda s: s.index):
        lines.append(f"SURF {s.index}")
        if s.is_stop:
            lines.append("  STOP")
        lines.append(f"  TYPE {s.type}")
        if s.comment:
            lines.append(f"  COMM {s.comment}")
        lines.append(f"  CURV {_num(s.curvature)} {1 if s.solve_radius == 1 else 0} 0 0 0 \"\"")
        for n in sorted(s.params.keys() | s.variable_params):
            value = s.params.get(n, 0.)
            if n > 12:
                lines.append(f'  XDAT {n - 12} {_num(value)} {int(n in s.variable_params)} 0 1 0 0 ""')
                continue
            lines.append(f"  PARM {n} {_num(value)}")
            if n in s.variable_params:
                lines.append(f"  VPAR {n}")
        lines.append(f"  DISZ {_num(s.thickness)}")
        after = (s.before or TiltDecenter()).reverse() if s.reverse_after else s.after
        for side, transform in ((1, s.before), (2, after)):
            if transform is not None:
                mode = 2 if side == 2 and s.reverse_after else 0
                values = " ".join(_num(v) for v in transform.values())
                lines.append(f"  SCBD {side} {transform.order} {mode} {values}")
        if "VDSZ" in s.raw:
            # 厚度变量：OpticStudio 存盘写成单独的 VDSZ 行（rtc fixtures/rounds 里所见）
            lines.append("  VDSZ 0 0")
        if "MAZH" in s.raw:
            lines.append(f"  {s.raw['MAZH']}")
        spec = s.material
        if isinstance(spec, Model):
            lines.append(f"  GLAS ___BLANK 1 0 {_num(spec.nd)} {_num(spec.vd)} {_num(spec.dpgf)} 0 0 0 0 0 ")
        elif isinstance(spec, Mirror):
            lines.append("  GLAS MIRROR 0 0 1.5 40 0 0 0 0 0 0 ")
        elif isinstance(spec, Catalog):
            lines.append(f"  GLAS {spec.name} 0 0 1.5 40 0 0 0 0 0 0 ")
        if s.conic:
            lines.append(f"  CONI {_num(s.conic)}")
        if "VCON" in s.raw:
            lines.append("  VCON")
        lines.append(f"  DIAM {_num(s.semi_diameter)} {1 if s.semi_fixed else 0} 0 0 1 \"\"")
        lines.append(f"  MEMA {_num(s.mech_semi_diameter)} {1 if s.mech_fixed else 0} 0 0 1 \"\"")
        if s.aperture_code:
            line = APERTURE_LINES_BY_CODE.get(s.aperture_code)
            if line is None:
                raise unsupported(f"surface {s.index} aperture code {s.aperture_code} cannot be written by rtc")
            maximum = s.semi_diameter if s.aperture_code == 10 else s.ap_max
            lines.append(f"  {line} {_num(s.ap_min)} {_num(maximum)} 0")
            if s.ap_dx or s.ap_dy:
                lines.append(f"  OBDC {s.ap_dx:.12E} {s.ap_dy:.12E}")
        lines.extend(f"  {s.raw[key]}" for key in SURFACE_PASSTHROUGH if key in s.raw)
    # 评价函数行在面之后、多重结构之前（OpticStudio 存盘的顺序；放在 MNUM 之后会被读成多重结构行）
    lines.extend(row.raw for row in lens.mfe)
    # 公差行在评价函数之后、MNUM 之前（同 OpticStudio 存盘的顺序）
    lines.extend((carried or {}).get("tail", []))
    if lens.mce:
        lines.append(f"MNUM {lens.num_configs} {lens.current_config}")
        if not lens.plain_configurations:
            from rtc import thermal

            thermal.refresh(lens)
        for row in lens.mce:
            if row.raw and not row.edited:
                # 没改过的行原样写回
                lines.append(row.raw)
            elif row.op == "MOFF":
                raise unsupported("a MOFF row without its file line cannot be written by rtc")
            else:
                lines.append(_config_line(row))
    return "\r\n".join(lines) + "\r\n"


def _config_line(row) -> str:
    """一个多重结构单元格的存盘行（OpticStudio 24.1 的列序）：操作数 面 结构 值 求解码 参数2 参数3 源结构 源行 比例 偏移 0 "" 0。
    数值写 17 位有效数字：OpticStudio 存盘只留 13 位，但读得进更长的（真机往返测试），优化结果读回不损失精度。"""
    solve = list(row.solve) + [0.0] * (7 - len(row.solve)) if row.solve else [0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 0.0]
    code, param2, param3, config, source = (int(v) if math.isfinite(v) else 0 for v in solve[:5])
    if row.op == "GLSS":
        value, ratio = f'"{row.text}"', f"{int(solve[5])} {float(solve[6]):.1f}"
    else:
        value, ratio = f"{row.value:.16E}", f"{solve[5]:.12E} {solve[6]:.12E}"
    return f'{row.op} {row.surface:3d} {row.config:3d} {value} {code} {param2} {param3} {config} {source} {ratio} 0 "" 0'


def write(lens, path, title: str | None = None, carried: dict[str, list[str]] | None = None) -> None:
    """按 OpticStudio 的存盘编码（UTF-16LE + BOM）写出。"""
    path.write_bytes(BOM + dump(lens, title, carried).encode("utf-16-le"))
