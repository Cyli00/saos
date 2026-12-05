"""rtc 后端：OpticStudio 镜头的内存副本（ctx.fast），以及 rtc 实例（SAOS_BACKEND=rtc）自己持有的镜头。
The rtc backend: an in-memory copy of an OpticStudio lens (ctx.fast), and the lens an rtc instance owns.

数值来自 rtc（ray tracing core，float64 序列追迹，同仓库的 `src/rtc`）。副本只用于探索；rtc 实例在需求阶段做可行性
核算，在设计阶段做变量、评价函数、优化、判定和轮次，交付前在 OpticStudio 上复测。副本建立时用
OpticStudio 自己的描述（describe_model）逐项核对：面型、参数、各波长折射率（INDX）、视场、波长、孔径和瞄准方式；rtc 复现
不了的设置一律报 BACKEND_UNSUPPORTED，不返回近似值。
Numbers come from rtc. A copy is for exploration; the rtc instance checks need-stage feasibility and runs
variables, merit functions, optimisation, checks and rounds in the design stage, re-measured on OpticStudio
before delivery. A copy is compared item by item with OpticStudio's own description; settings rtc cannot reproduce raise
BACKEND_UNSUPPORTED.
"""

from __future__ import annotations

import copy
import json
import math
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from rtc import grin
from rtc import registry as rtc_registry
from rtc import solves as lde_solves

from saos.backend import rtc_lens
from saos.backend.base import DEFAULT_SUBSTITUTE_CATALOG, MATERIAL_MODES, Backend, check_field, check_size, parse_numeric
from saos.prescription import POLARIZATION_METHODS
from saos.protocol import ErrorCode, SaosError

PLAIN_SOLVES = ("Fixed", "Variable")
SURFACE_APERTURES = {"None": 0, "CircularAperture": 1, "CircularObscuration": 2, "Spider": 3, "RectangularAperture": 4,
                     "RectangularObscuration": 5, "EllipticalAperture": 6, "EllipticalObscuration": 7, "FloatingAperture": 10}
# 系统孔径类型：OpticStudio 的名字 ↔ .zmx 的写法。float_by_stop 的孔径值由光阑半口径定，文件里没有数值。
APERTURE_TYPES = {"EntrancePupilDiameter": "EPD", "ImageSpaceFNum": "FNO", "ObjectSpaceNA": "OBNA", "FloatByStopSize": "FLOA",
                  "ObjectConeAngle": "CONE", "ParaxialWorkingFNum": "WFNO"}
APERTURE_NAMES = {v: k for k, v in APERTURE_TYPES.items()}
FIELD_NAMES = {"ANGLE": "Angle", "OP1": "ObjectHeight", "OP2": "ParaxialImageHeight", "OP4": "TheodoliteAngle", "OP3": "RealImageHeight"}
# 与 OpticStudio 逐条追迹对过账的面型（.zmx 类型码）
RECONCILED_TYPES = ("STANDARD", "EVENASPH", "BICONIC", "BICONICX", "PARAXIAL", "COORDBRK",
                    *rtc_lens.SURFACE_TYPES)
MIRROR_TYPES = {"STANDARD", "RETROREF", "EVENASPH", "BICONICX"}
GEOMETRY_TOL = 1e-9
INDEX_TOL = 1e-8
# 已与 OpticStudio 对过账的材料计算路径；见文件内说明
ADMITTED_FILE = Path(__file__).with_name("rtc_admitted.json")
# rtc 能算的操作数；参数约定同 OpticStudio 的评价函数（Int1、Int2、Hx、Hy、Px、Py…）
RAY_OPERANDS = frozenset({"REAX", "REAY", "REAZ", "REAR", "REAA", "REAB", "REAC", "RANG", "RAID", "RAED",
                          "RAGX", "RAGY", "RAGZ", "RAGA", "RAGB", "RAGC"})
# 三阶像差（波数，Int1 = 面，SPHA/COMA/ASTI/FCUR 的 0 为各面之和、DIST 的 0 为畸变百分比，Int2 = 波长）
# 与近轴光线：rtc.seidel，同轴 Standard / Even Asphere 折射面
SEIDEL_OPERANDS = {"SPHA": "W040", "COMA": "W131", "ASTI": "W222", "FCUR": "W220P", "DIST": "W311"}
PARAXIAL_OPERANDS = frozenset({*SEIDEL_OPERANDS, "PETC", "PARY", "PATY"})
BUILTIN_OPERANDS = frozenset({"EFFL", "WFNO", "ISFN", "TOTR", "TTHI", "EPDI", "ENPP", "EXPP", "EXPD", "PETZ", "INDX", "SSAG", "CONF",
                              *PARAXIAL_OPERANDS})
# rtc 各模块登记的操作数（rtc.registry），与上面的名字不重叠
REGISTERED_OPERANDS = rtc_registry.OPERANDS.table()
SYSTEM_OPERANDS = BUILTIN_OPERANDS | frozenset(REGISTERED_OPERANDS)
# 其中已与 OpticStudio 批量追迹或操作数实测逐值对过账的（rtc.operands 的说明）；其余按手册定义实现
# EFFL 对 tests/fixtures/cases/reference.json 的真值到 1e-9；SPHA、COMA、ASTI、FCUR 2026-11-10 真机逐面差 1.3e-15 波。
# DIST 与 ctx.seidel 整表（SEIDEL）不在内：OpticStudio 的 Seidel 表 W311 与它自己的 DIST 操作数差 3e-3 波
RECONCILED_OPERANDS = frozenset({"RAED", "REAX", "REAY", "REAC", "INDX", "SSAG", "EXPP", "EXPD", "CONF", "EFFL", "SPHA", "COMA", "ASTI", "FCUR",
                                 "REAR", "RANG", "REAZ", "REAA", "REAB", "RAGX", "RAGY", "RAGZ", "RAGA", "RAGB", "RAGC",
                                 "TOTR", "TTHI", "ISFN", "WFNO", "EPDI", "ENPP", "PETZ", "PETC", "PARY", "PATY",
                                 *(name for name, operand in REGISTERED_OPERANDS.items() if operand.reconciled)})

WAVE_ANALYSES = frozenset({"FFTPSF", "FFTMTF", "HUYGENSPSF", "HUYGENSMTF", "HUYGENS", "WAVEFRONTMAP"})
SAMPLED_MTF = frozenset({"MTFT", "MTFS", "MTFA", "MTFN", "MTFX"})

AUTO_SEMI = "automatic semi-diameters (pupil-rim rays of every field and wavelength)"
# 不依赖自动半口径的操作数：半口径只经三处进入数值，Float By Stop Size 的光阑半口径（定孔径）、浮动孔径的裁切（只改
# 渐晕标记，REA* 照旧给坐标）和按半口径取点的边厚类操作数（不在这里）。这些操作数在半口径改成 0.5–3 倍时逐位不变
# （tests/test_trust.py 在 reflective、iris 上验证，含每面浮动孔径）。只在半口径不定孔径时成立，见 affected_by。
# 名单单列，不跟 RECONCILED_OPERANDS 走：新准入的操作数要先证明不读半口径再加进来
SEMI_INDEPENDENT = frozenset({"REAX", "REAY", "REAC", "INDX", "SSAG", "EXPP", "EXPD", "CONF", "EFFL", "SPHA", "COMA", "ASTI", "FCUR"})

# wavefront_rms 的光瞳取样（每边点数）
WAVEFRONT_GRID = 64
# rtc 实例能解析的多重结构操作数（rtc.thermal.SUPPORTED_OPS）；CHZN 只有 0
THERMAL_OPS = frozenset({"THIC", "CRVT", "CONN", "PRAM", "SDIA", "MCSD", "CHZN", "GLSS", "TEMP", "PRES", "MOFF"})
# .zmx 面型 → OpticStudio 的 TypeName（结构指纹按它比较）
TYPE_NAMES = {"COORDBRK": "Coordinate Break", "STANDARD": "Standard", "EVENASPH": "Even Asphere", "PARAXIAL": "Paraxial", "BICONIC": "Biconic",
              "ABCDSURF": "ABCD", "RETROREF": "Retro Reflect",
              "GRID_SAG": "Grid Sag", "GRID_PHA": "Grid Phase", "CUSPLINE": "Cubic Spline", "XCUSPLIN": "Extended Cubic Spline",
              "PERIODIC": "Periodic", "ODDCOSIN": "Odd Cosine", "BICONICX": "Biconic", "TOROIDAL": "Toroidal", "BICONICZ": "Biconic Zernike",
              "ALTERNAT": "Alternate Even", "ALTERNAO": "Alternate Odd", "ODDASPHE": "Odd Asphere", "XASPHERE": "Extended Asphere", "XOSPHERE": "Extended Odd Asphere",
              "XPOLYNOM": "Extended Polynomial", "POLYNOMI": "Polynomial", "TILTSURF": "Tilted", "QED_TYPE": "Q-Type Asphere",
              "SUPERCON": "Superconic", "IRREGULA": "Irregular", "CONJUGAT": "Conjugate",
              "FZERNSAG": "Zernike Fringe Sag", "SZERNSAG": "Zernike Standard Sag", "AZERNSAG": "Zernike Annular Standard Sag",
              "OFFAXISCF": "Off-Axis Conic Freeform", "QFREEFORM": "Q-Type Freeform",
              "CHEBYSHV": "Chebyshev Polynomial", "PARAX_XY": "Paraxial XY", "BINARY_1": "Binary 1", "BINARY_2": "Binary 2", "BINARY_3": "Binary 3", "BINARY_4": "Binary 4", "ZONEPLAT": "Zone Plate", "DGRATING": "Diffraction Grating",
              "RGRATING": "Radial Grating", "TOROGRAT": "Toroidal Grating", "ELLIGRAT": "Elliptical Grating 1",
              "ELLIGRA2": "Elliptical Grating 2", "VARLSGRT": "Variable Line Space Grating",
              "FZERNPHA": "Zernike Fringe Phase", "SZERNPHA": "Zernike Standard Phase", "AZERNPHA": "Zernike Annular Phase",
              "HOLOGRM1": "Hologram 1", "HOLOGRM2": "Hologram 2", "FRESNELS": "Fresnel", "XFRESNEL": "Extended Fresnel",
              "CFRESNEL": "Cylinder Fresnel", "GEN_FRES": "Generalized Fresnel"}
UNREAD_SETTINGS: tuple[str, ...] = ()
# 局部优化 cycles 与迭代次数；auto 也有上限
CYCLES = {"auto": 200, "1": 1, "5": 5, "10": 10, "50": 50}
# 换料时每面在目录里取 n、V 最近的这么多种
SUBSTITUTE_NEIGHBOURS = 8
# FFT MTF 的光瞳采样上限（每边点数）


@lru_cache(maxsize=1)
def admitted_paths() -> frozenset[str]:
    return frozenset(json.loads(ADMITTED_FILE.read_text(encoding="utf-8"))["paths"])


def catalog_indices(names, catalogs, glass_dir: Path | None, environment: tuple[float, float, bool],
                    wavelengths_um, admitted_only: bool = True) -> tuple[dict[str, list[float]], dict[str, str]]:
    """不建镜头，按准入表在 rtc 材料层算目录玻璃在各波长的折射率（与 OpticStudio INDX 差 ≤ 1e-8 的路径才算；admitted_only=False
    时 rtc 实例照算未准入的路径）。environment 是 (温度 °C, 压力 atm, 是否按环境修正)。返回 {牌号: [n…]} 与 {牌号: 没算的原因}。
    Catalog indices from rtc's material layer, admitted paths only unless admitted_only is False (the rtc instance)."""
    from rtc.material import Catalog, Environment, GlassCatalog, MaterialInvalid, MaterialUnsupported, resolve

    catalog = GlassCatalog(glass_dir) if glass_dir else GlassCatalog()
    env = _material_call(Environment, *environment)
    values, skipped = {}, {}
    for name in names:
        try:
            medium = resolve(Catalog(name), catalog, list(catalogs))
            path = medium.path(env)
            if admitted_only and path not in admitted_paths():
                skipped[name] = f"material path {path} is not reconciled with OpticStudio INDX"
                continue
            values[name] = [float(medium.index(w, env)) for w in wavelengths_um]
        except (MaterialInvalid, MaterialUnsupported) as exc:
            skipped[name] = str(exc)
    return values, skipped


def _unsupported(message: str, problems: list[str] | None = None) -> SaosError:
    return SaosError(ErrorCode.BACKEND_UNSUPPORTED, message, {"problems": problems} if problems else None)


def _material_call(operation, *args, **kwargs):
    """材料层错误只在这里转成 saos 错误：参数本身无效报 BAD_ARGS，rtc 复现不了报 BACKEND_UNSUPPORTED。"""
    from rtc.material import MaterialInvalid, MaterialUnsupported

    try:
        return operation(*args, **kwargs)
    except MaterialInvalid as exc:
        raise SaosError(ErrorCode.BAD_ARGS, str(exc)) from exc
    except MaterialUnsupported as exc:
        raise _unsupported(str(exc)) from exc


def _aperture_value(lens) -> float:
    """系统孔径的数值：Float By Stop Size 由光阑半口径定（OpticStudio 的 ApertureValue 报的也是它）。"""
    if lens.aperture_type != "FLOA":
        return float(lens.aperture_value)
    stop = next((s for s in lens.surfaces if s.is_stop), None)
    return float(stop.semi_diameter) if stop is not None else 0.0


def _same(a: float, b: float, tol: float = GEOMETRY_TOL) -> bool:
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


class _Source:
    """rtc.registry 求值用的镜头与系统来源：当前结构、材料已准入。"""

    def __init__(self, backend: "RtcBackend"):
        self.backend = backend
        self.lens = backend.lens
        self.pop_settings = backend.pop_settings

    def lens_view(self):
        return self.backend._lens_view()

    def system(self, wave: int):
        return self.backend._system(wave)

    def thickness_span(self, first: int, last: int) -> float:
        b = self.backend
        if not 1 <= first <= last < len(b.lens.surfaces):
            raise ValueError(f"ZTHI: invalid surface range {first}..{last}")
        if b.configuration_count() == 1:
            return 0.0
        if not any(surface.solves for surface in b.lens.surfaces):
            lengths = [sum(b.lens.thickness(i, c) for i in range(first, last + 1)) for c in range(1, b.configuration_count() + 1)]
        else:
            probe = copy.copy(b)
            probe.lens = copy.deepcopy(b.lens)
            probe.held, probe.unverified_paths, probe._systems, probe._view = dict(b.held), set(b.unverified_paths), {}, None
            lengths = []
            for c in range(1, b.configuration_count() + 1):
                probe.select_configuration(c)
                lengths.append(sum(probe.lens.thickness(i, c) for i in range(first, last + 1)))
        return max(lengths) - min(lengths)


class RtcBackend(Backend):
    """一份镜头在 rtc 里的内存模型。model 是同一镜头的 ZosBackend.describe_model(None)；给出时逐项核对。
    freeze_solves=False 时镜头带有 rtc 不重算的求解就拒绝改参数，True 时这些求解保持存盘时的值。
    pop_settings 可给出 rtc.pop.PopSettings 以指定 POPD、POPI 和 FICP 的源场、采样与接收模。
    An in-memory rtc model of one lens. model is ZosBackend.describe_model(None) of the same lens and is compared
    item by item. With freeze_solves False, parameter changes are refused while the lens holds solves rtc does not
    recompute; with True those solved values stay as saved."""

    def __init__(self, path: Path | None, model: dict[str, Any] | None = None, *, glass_dir: Path | None = None,
                 freeze_solves: bool = False, standalone: bool = False, pop_settings=None):
        from rtc import zmx
        from rtc.material import GlassCatalog, MaterialInvalid, MaterialUnsupported

        # standalone：SAOS_BACKEND=rtc 的实例自己持有镜头（处方搭建、读写 .zmx），没有 OpticStudio 可对照；
        # 按手册定义实现、未对账的路径照算，用到的列进 unverified()
        self.standalone = bool(standalone)
        self.pop_settings = pop_settings
        # standalone 镜头改过、还没存盘
        self._dirty = False
        # 本次脚本用到的操作数，provenance() 取走后清空
        self._used: set[str] = set()
        self.glasses = GlassCatalog(glass_dir) if glass_dir else None
        self.model = model
        self.freeze_solves = bool(freeze_solves)
        self._systems: dict[tuple[int, int], Any] = {}
        # 介质与折射率缓存，跨改参数后的系统重建复用（环境与玻璃库在副本里不变）
        self._media: dict = {}
        # 建立时 OpticStudio INDX 逐值确认过的 (材料描述, 波长)：未准入的材料路径只在这些点上可用
        self.confirmed: set = set()
        # 与 OpticStudio 交接这份镜头时的逐值比对（saos.handover），换镜头时清空
        self.handover: dict[str, Any] | None = None
        # 被求解锁住的参数：键 → 求解类型
        self.held: dict[str, str] = {}
        # standalone 时用到的未准入材料路径
        self.unverified_paths: set[str] = set()
        self.path = Path(path) if path is not None else None
        self.lens = None
        self.config = 1
        # 设计阶段：评价函数行随镜头存盘；换料变量的 .zmx 写法没见过，只在内存里
        self.merit: list = []
        self.material_vars: dict[int, dict[str, str]] = {}
        # 读入文件里 rtc 不建模、存盘时原样带过去的行（rtc_lens.carried_lines）
        self._carried: dict[str, list[str]] | None = None
        self._glass_tables: dict[str, list] = {}
        # 当前结构解析后的镜头（Lens.configured），改参数或换结构时清空；只有厚度行的镜头用不到
        self._view = None
        if path is None:
            if not self.standalone:
                raise SaosError(ErrorCode.BAD_ARGS, "an rtc copy needs a lens file")
            return
        if self.standalone:
            self.load(self.path)
            return
        try:
            lens = zmx.parse(self.path)
        except OSError as exc:
            raise SaosError(ErrorCode.FILE_NOT_FOUND, f"cannot read {self.path}: {exc}") from exc
        except (MaterialInvalid, MaterialUnsupported) as exc:
            # 文件内容不是脚本参数：材料或环境行读不了一律算 rtc 复现不了
            raise _unsupported(f"rtc cannot read the materials or environment of {self.path}: {exc}") from exc
        except (ValueError, NotImplementedError) as exc:
            raise _unsupported(f"rtc cannot read the lens data of {self.path}: {exc}") from exc
        self._adopt(lens)

    @classmethod
    def from_lens(cls, lens, *, recompute=True):
        """从内存处方建立独立编辑器。已求解的处方可用 recompute=False 保留光学状态。"""
        import copy

        backend = cls(None, standalone=True)
        backend._adopt(copy.deepcopy(lens), recompute=recompute)
        return backend

    def _adopt(self, lens, *, recompute=True, confirmed=()) -> None:
        """核对并接手一份 rtc 镜头：适用范围、与 OpticStudio 描述的逐项比较（有 model 时）、逐波长建系统；
        standalone 时再重算求解与自动半口径。失败时不留下半接手的镜头。confirmed 是材料与环境都相同的镜头上
        已经 INDX 确认过的 (材料, 波长)，例如只改了公差补偿器的副本。
        Check and take over an rtc lens: scope, item-by-item comparison with OpticStudio's description (with a model),
        one system per wavelength; standalone also recomputes solves and automatic semi-diameters. Nothing is kept on failure.
        confirmed carries INDX confirmations from a lens with the same materials and environment."""
        from saos.backend import rtc_merit

        merit = rtc_merit.from_lens(lens)
        previous = (self.lens, self.config, dict(self.held), set(self.unverified_paths), set(self.confirmed), self.handover)
        self.lens, self.config, self.held = lens, lens.current_config, {}
        lens.glass_lookup = self._glass_lookup
        self._view = None
        # INDX 确认的键不含环境，只对确认时的那份镜头有效
        self.unverified_paths.clear()
        self.confirmed.clear()
        self.confirmed.update(confirmed)
        self.handover = None
        self._systems.clear()
        try:
            self._check_lens()
            for s in lens.surfaces:
                self.held.update({f"{s.index}.{col}": solve.kind for col, solve in s.solves.items()})
            if self.standalone and recompute:
                self._recompute(from_file=bool(lens.path))
        except BaseException:
            self.lens, self.config, self.held, self.unverified_paths, self.confirmed, self.handover = previous
            self._systems.clear()
            self._view = None
            raise
        self.merit, self.material_vars = merit, {}

    def _check_lens(self) -> None:
        model = self.model
        problems = self._file_problems()
        if model is not None:
            problems += self._model_problems(model)
        if problems:
            raise _unsupported("rtc cannot reproduce this lens: " + "; ".join(problems), problems)
        if model is not None:
            mismatches = self._compare(model)
            if mismatches:
                raise SaosError(ErrorCode.VERIFY_FAILED, "the rtc copy does not match OpticStudio: " + "; ".join(mismatches[:8]),
                                {"mismatches": mismatches})
        # 材料准入要用到上面的逐值确认，所以各波长系统最后才建
        problems = self._system_problems()
        if problems:
            raise _unsupported("rtc cannot reproduce this lens: " + "; ".join(problems), problems)

    # ---- 适用范围

    def _file_problems(self) -> list[str]:
        from rtc import geometry

        lens = self.lens
        out = []
        if lens.units.upper() != "MM":
            out.append(f"lens units {lens.units} (rtc works in mm)")
        mode = lens.raw.get("MODE", "MODE SEQ").split()
        if len(mode) > 1 and mode[1].upper() != "SEQ":
            out.append("not a sequential system")
        finite = math.isfinite(lens.surface(0).thickness)
        if self.standalone:
            from saos.backend import rtc_lens

            # rtc 实例要写回 .zmx：不认识的面块行（例如未实现的拾取求解）照算或丢掉都会让存盘的镜头与算的不同
            out += [f"{line} (a .zmx line rtc neither models nor carries over)" for line in rtc_lens.unknown_surface_lines(lens)]
        if lens.aperture_type not in APERTURE_NAMES:
            out.append(f"unsupported system aperture {lens.aperture_type}")
        elif lens.aperture_type in ("OBNA", "CONE", "WFNO") and not 0 < lens.aperture_value < {"CONE": 90, "OBNA": 1, "WFNO": math.inf}[lens.aperture_type]:
            out.append(f"unsupported {lens.aperture_type} aperture value {lens.aperture_value}")
        if lens.field_type not in FIELD_NAMES or (lens.field_type == "OP1" and not finite):
            out.append(f"unsupported field type {lens.field_type} for this object conjugate")
        if lens.aperture_type in ("OBNA", "CONE") and not finite:
            out.append("object space NA or object cone angle with the object at infinity")
        if lens.afocal_unit and (lens.aperture_type in ("FNO", "WFNO") or lens.field_type in ("OP2", "OP3")):
            out.append("image height and image F-number require a focal image space")
        if lens.telecentric_object and (not finite or lens.field_type in ("ANGLE", "OP4") or lens.ray_aiming
                or lens.aperture_type not in ("OBNA", "CONE", "WFNO")):
            out.append("incompatible telecentric object-space settings")
        if lens.aperture_type in ("CONE", "WFNO") or lens.field_type in ("OP2", "OP3", "OP4") or lens.telecentric_object:
            if any(s.has_pose for s in lens.surfaces) or (lens.ray_aiming and not lens.direct_stop_aim):
                out.append("these field and aperture settings require a centred system with aiming off or a supported uncached plane stop")
        if lens.field_type == "OP3" and np.any(lens.vignetting):
            out.append("real image height with vignetting factors")
        if lens.field_type == "OP4" and any(abs(x) >= 90 or abs(y) >= 90 for x, y, _ in lens.fields):
            out.append("backward theodolite fields")
        if lens.aperture_type == "FNO" and finite:
            out.append("image space F/# with a finite object distance")
        if not self.standalone and not lens.direct_stop_aim and (lens.ray_aiming or any(s.has_pose for s in lens.surfaces)):
            if finite or lens.aperture_type == "OBNA":
                out.append("finite object with ray aiming or coordinate transforms on an rtc copy")
            elif lens.ray_aiming == 1 and not (lens.aperture_type == "FLOA" and any(s.has_pose for s in lens.surfaces)):
                out.append("paraxial ray aiming on an rtc copy requires a tilted/decentred float-by-stop lens")
        if "ENVD" not in lens.raw:
            out.append("missing ENVD (the environment cannot be checked)")
        if not lens.active_wavelengths:
            out.append("no active wavelengths")
        if lens.surface(0).material is not None:
            out.append("rtc assumes air in object space")
        allowed = THERMAL_OPS
        others = sorted({row.op for row in lens.mce if row.op not in allowed})
        if others:
            out.append(f"multi-configuration operands {others} (rtc applies {sorted(allowed - {'MOFF'})})")
        if not lens.plain_configurations:
            if not self.standalone and any(r.solve_code == lens.thermal_code for r in lens.mce):
                out.append("thermal pickups require the standalone rtc instance")
            for s in lens.surfaces[1:]:
                if s.type.upper() not in ("STANDARD", "EVENASPH"):
                    for row in lens.mce:
                        if row.surface == s.index and not (s.type in grin.KINDS and row.op == "GLSS"):
                            out.append(f"surface {s.index} type {s.type}: multi-configuration {row.op} is not reconciled")
                            break
        for row in lens.mce:
            if row.solve_code not in (0, 1, 2, lens.thermal_code):
                out.append(f"multi-configuration row {row.op} {row.surface} solve code {row.solve_code} (rtc knows fixed, variable, pickup and thermal)")
                break
        # 下面几条路径没有 OpticStudio 真值，对账前拒绝
        try:
            geometry.alternate_start(lens.surfaces)
        except NotImplementedError as exc:
            out.append(str(exc))
        mirrors = [s.index for s in lens.surfaces[1:] if s.mirror]
        for s in lens.surfaces[1:]:
            if s.aperture_code not in SURFACE_APERTURES.values():
                out.append(f"surface {s.index} aperture code {s.aperture_code} (not reconciled with OpticStudio)")
            if s.mirror and s.type.upper() not in MIRROR_TYPES:
                out.append(f"surface {s.index} is a {s.type} mirror (reconciled mirror types: {sorted(MIRROR_TYPES)})")
            if s.type.upper() == "PARAXIAL" and mirrors and mirrors[0] < s.index:
                out.append(f"surface {s.index} is a paraxial surface after a mirror (not reconciled with OpticStudio)")
            if s.type.upper() not in RECONCILED_TYPES:
                out.append(f"surface {s.index} type {s.type} (not reconciled with OpticStudio)")
                continue
            try:
                geometry.make(s).row()
            except (ValueError, NotImplementedError) as exc:
                out.append(f"surface {s.index} type {s.type}: {exc}")
        return out

    def _system_problems(self) -> list[str]:
        """逐波长建 rtc 系统：材料准入、折射率、面型参数等在这里暴露。"""
        for config in range(1, self.configuration_count() + 1):
            if not self.lens.plain_configurations:
                try:
                    self._configured(config)
                except (ValueError, KeyError) as exc:
                    return [f"configuration {config}: {exc}"]
        for wave in range(1, len(self.lens.active_wavelengths) + 1):
            try:
                system = self._system(wave)
                if self.lens.aperture_type == "CONE" and system.object_thickness + system.entrance_pupil()[0] <= 0:
                    return ["object cone angle requires a real entrance pupil as seen from the object"]
            except SaosError as exc:
                return [f"wavelength {wave}: {exc.message}"]
            except (NotImplementedError, KeyError, ValueError) as exc:
                return [f"wavelength {wave}: {exc}"]
        return []

    def _model_problems(self, model: dict[str, Any]) -> list[str]:
        out = []
        if model.get("mode") == "non_sequential":
            return ["non-sequential system"]
        ap = model.get("aperture", {})
        if ap.get("type") not in APERTURE_TYPES:
            out.append(f"system aperture {ap.get('type')}")
        if model.get("ray_aiming") not in ("Off", "Paraxial", "Real"):
            out.append(f"ray aiming {model.get('ray_aiming')}")
        fields = model.get("fields", {})
        if fields.get("type") not in FIELD_NAMES.values():
            out.append(f"field type {fields.get('type')}")
        operands = {op.get("type") for op in model.get("configurations", {}).get("operands", [])}
        if operands - THERMAL_OPS:
            out.append(f"multi-configuration operands {sorted(operands - THERMAL_OPS)}")
        for s in model.get("surfaces", []):
            i = int(s["index"])
            td = s.get("tilt_decenter") or {}
            if td.get("coordinate_return") or td.get("after_mode") not in (None, "ReverseSurface"):
                out.append(f"surface {i} unsupported coordinate return or tilt/decenter mode: {td}")
            kind = (s.get("aperture") or {}).get("type", "None")
            if kind not in SURFACE_APERTURES:
                out.append(f"surface {i} aperture {kind}")
            elif (s.get("aperture") or {}).get("picked_up_from"):
                out.append(f"surface {i} aperture picked up")
            solves = {**(s.get("solves") or {}), **{f"par{p['par']}": p.get("solve", "Fixed") for p in s.get("params", [])}}
            for name, solve in solves.items():
                if name in ("material", "semi_diameter", "mech_semi_diameter"):
                    continue
                if solve == "ConfigPickup" and self._surface_cell(i, name) is not None:
                    continue
                if solve not in PLAIN_SOLVES:
                    self.held[f"{i}.{name}"] = solve
            if kind == "FloatingAperture" and (s.get("solves") or {}).get("semi_diameter") not in PLAIN_SOLVES:
                self.held[f"{i}.semi_diameter"] = str((s.get("solves") or {}).get("semi_diameter"))
            if (s.get("solves") or {}).get("material") == "SurfacePickup" and "material" in self.lens.surface(i).solves:
                self.held[f"{i}.material"] = "SurfacePickup"
            elif (s.get("solves") or {}).get("material") == "ConfigPickup" and self._surface_cell(i, "material") is not None:
                continue
            elif (s.get("solves") or {}).get("material") not in (None, "Fixed", "Variable", "MaterialModel", "MaterialSubstitute"):
                out.append(f"surface {i} material solve {s['solves']['material']}")
        return out

    def _compare(self, model: dict[str, Any]) -> list[str]:
        """逐项比较存盘副本与 OpticStudio 的描述；返回不一致的条目。/ Compare the copy with OpticStudio's description."""
        lens = self.lens
        out = []
        environment = model.get("environment")
        if not isinstance(environment, dict):
            out.append("OpticStudio environment is missing")
        else:
            actual = lens.environment
            for name in ("temperature", "pressure"):
                value = environment.get(name)
                if not isinstance(value, (int, float)) or not _same(float(value), getattr(actual, name)):
                    out.append(f"environment {name}: OpticStudio {value}, file {getattr(actual, name)}")
            if environment.get("adjust_index") is not actual.adjust:
                out.append(f"environment adjust_index: OpticStudio {environment.get('adjust_index')}, file {actual.adjust}")
        ap = model.get("aperture", {})
        if bool(ap.get("telecentric_object")) != lens.telecentric_object:
            out.append("object telecentricity differs from file")
        apod = model.get("apodization")
        if apod and (apod.get("type") != lens.apodization or
                     (lens.apodization == "Gaussian" and not _same(float(apod.get("factor", 0)), lens.apodization_factor))):
            out.append("pupil apodization differs from file")
        if bool(ap.get("afocal_image")) != bool(lens.afocal_unit) or (ap.get("afocal_units") and ap["afocal_units"].lower() != lens.afocal_unit):
            out.append("afocal image space or angular units differ from file")
        want_ap = APERTURE_TYPES.get(ap.get("type"))
        if want_ap != lens.aperture_type or not _same(float(ap.get("value", 0.0)), _aperture_value(lens)):
            out.append(f"aperture {ap.get('type')} {ap.get('value')} vs file {lens.aperture_type} {_aperture_value(lens)}")
        if {"Off": 0, "Paraxial": 1, "Real": 2}.get(model.get("ray_aiming")) != lens.ray_aiming:
            out.append(f"ray aiming {model.get('ray_aiming')} vs file {lens.ray_aiming}")
        fields = model.get("fields", {})
        if fields.get("type") != FIELD_NAMES.get(lens.field_type):
            out.append(f"field type {fields.get('type')} vs file {lens.field_type}")
        if str(fields.get("normalization", "")).lower() != lens.field_normalization:
            out.append(f"field normalization {fields.get('normalization')} vs file {lens.field_normalization}")
        items = fields.get("items", [])
        if len(items) != len(lens.fields) or not all(_same(f["x"], x) and _same(f["y"], y) for f, (x, y, _) in zip(items, (rtc_lens.field_row(lens.field_type, *row) for row in lens.fields))):
            out.append("field points differ from the file")
        for k, (f, mine) in enumerate(zip(items, lens.vignetting or [])):
            theirs = f.get("vignetting") or {}
            for name, value in zip(("VDX", "VDY", "VCX", "VCY", "VAN"), mine):
                if not _same(float(theirs.get(name, 0.0)), float(value)):
                    out.append(f"field {k + 1} vignetting {name}: OpticStudio {theirs.get(name)}, file {value}")
        waves = model.get("wavelengths", [])
        if len(waves) != len(lens.active_wavelengths) or not all(_same(w["um"], um) for w, (um, _) in zip(waves, lens.active_wavelengths)):
            out.append("wavelengths differ from the file")
        primary = next((k for k, w in enumerate(waves, 1) if w.get("primary")), 1)
        if primary != lens.primary_wave:
            out.append(f"primary wavelength {primary} vs file {lens.primary_wave}")
        surfaces = model.get("surfaces", [])
        if len(surfaces) != len(lens.surfaces):
            return out + [f"{len(surfaces)} surfaces in OpticStudio, {len(lens.surfaces)} in the file"]
        stop = model.get("stop_surface")
        if stop is not None and stop != lens.stop_index:
            out.append(f"stop surface {stop} vs file {lens.stop_index}")
        for s in surfaces:
            i = int(s["index"])
            mine = lens.surface(i)
            theirs = s.get("tilt_decenter") or {}
            geometry = self._tilt_decenter(mine)
            for key in set(theirs) | set(geometry):
                if key.endswith("_order") and key not in theirs:
                    continue
                expected, actual = theirs.get(key, 0), geometry.get(key, 0)
                if isinstance(expected, str) or isinstance(actual, str):
                    agrees = expected == actual
                else:
                    agrees = _same(expected, actual)
                if not agrees:
                    out.append(f"surface {i} tilt/decenter {key}: {expected} vs {actual}")
            # 像面之后没有介质，存盘时写 INFINITY、OpticStudio 读作 0，不参与追迹
            names = ("radius", "conic") if i == len(surfaces) - 1 else ("radius", "thickness", "conic")
            if mine.type in ("PARAXIAL", "COORDBRK"):
                # 这两种平面没有圆锥系数，ZOS-API 可能读为 inf。
                names = tuple(n for n in names if n != "conic")
            for name in names:
                got, want = float(self.get_param(f"{i}.{name}")), float(s[name])
                if name == "radius":
                    # 平面在 OpticStudio 里读作 inf 或 0
                    got, want = (math.inf if v == 0 else v for v in (got, want))
                if not _same(want, got):
                    out.append(f"surface {i} {name} {s[name]} vs {got}")
            for p in s.get("params", []):
                if isinstance(p.get("value"), (int, float)) and not _same(float(p["value"]), float(mine.params.get(int(p["par"]), 0.0))):
                    out.append(f"surface {i} par{p['par']} {p['value']} vs {mine.params.get(int(p['par']), 0.0)}")
            kind = (s.get("aperture") or {}).get("type", "None")
            if SURFACE_APERTURES.get(kind, -1) != mine.aperture_code:
                out.append(f"surface {i} aperture {kind} vs file code {mine.aperture_code}")
            if i == 0 or i == len(surfaces) - 1:
                continue
            indices = s.get("n", [])
            if len(indices) != len(lens.active_wavelengths):
                out.append(f"surface {i}: INDX data does not cover every active wavelength")
                continue
            out += self._confirm_indices(mine, indices)
        object_n = (surfaces[0].get("n") or [1.0])[0] if surfaces else 1.0
        if abs(float(object_n) - 1.0) > INDEX_TOL:
            out.append(f"object space index {object_n} (rtc assumes air)")
        return out

    def reconcile(self, model: dict[str, Any]) -> list[str]:
        """rtc 实例与 OpticStudio 交接同一份镜头时（standalone）：与它的 describe_model(None) 逐项比较，返回不一致的条目，
        不报错。INDX 一致的材料点记入 confirmed，各波长系统随之重建，未对账的材料路径相应减少。
        On a handover of the same lens with OpticStudio (standalone): compare with its describe_model(None) and return
        the mismatches without raising. Materials whose INDX agrees are confirmed, so the systems are rebuilt and fewer
        material paths stay unverified."""
        mismatches = self._compare(model)
        self._systems.clear()
        self.unverified_paths.clear()
        problems = self._system_problems()
        if problems:
            raise _unsupported("rtc cannot reproduce this lens: " + "; ".join(problems), problems)
        return mismatches

    def _confirm_indices(self, s, indices) -> list[str]:
        """一面的面后介质逐波长与 OpticStudio 的 INDX 比较；一致的 (材料, 波长) 记入 confirmed。
        rtc 算不了的材料不算不一致，留给 _system_problems 报 BACKEND_UNSUPPORTED。"""
        from rtc.material import MaterialInvalid, MaterialUnsupported, resolve

        view = self._lens_view()
        source = view.surface(self._incident_surface(s).index)
        env = source.local_environment or view.environment
        out = []
        material = source.material
        if source.type in grin.KINDS:
            for w, ((um, _), n_zos) in enumerate(zip(view.active_wavelengths, indices), 1):
                if abs(self._grin_index(source, um)-float(n_zos)) > INDEX_TOL:
                    out.append(f"surface {s.index} GRIN vertex index differs at wavelength {w}")
            return out
        try:
            medium = resolve(material, self._catalog(), self.lens.catalogs)
        except (MaterialInvalid, MaterialUnsupported):
            return out
        for w, ((um, _), n_zos) in enumerate(zip(self.lens.active_wavelengths, indices), 1):
            try:
                n_rtc = float(medium.index(um, env, reference=view.environment))
            except (MaterialInvalid, MaterialUnsupported):
                continue
            if abs(float(n_zos) - n_rtc) <= INDEX_TOL:
                self.confirmed.add((material, um))
            else:
                out.append(f"surface {s.index} index at wavelength {w}: OpticStudio {n_zos}, rtc {n_rtc}")
        return out

    def _incident_surface(self, s):
        """INDX 读的那一面：反射面报入射侧介质（reflective 实测，玻璃内的反射面报玻璃折射率），其余面报面后介质。"""
        while s.mirror or s.type == "COORDBRK":
            s = self.lens.surfaces[s.index - 1]
        return s

    # ---- rtc 系统

    def _catalog(self):
        from rtc.system import catalog

        return self.glasses if self.glasses is not None else catalog()

    def _glass_lookup(self, name: str, catalogs: list[str]):
        return self._catalog().get(name, catalogs)

    def _configured(self, config: int):
        """Lens.configured，错误转成 saos 错误。/ Lens.configured with its errors turned into saos errors."""
        from rtc.thermal import ThermalUnsupported

        try:
            return self.lens.configured(config)
        except ThermalUnsupported as exc:
            raise _unsupported(f"rtc: {exc}") from exc

    def _sync(self) -> None:
        """让 lens.surfaces 和环境等于当前结构的值，同 OpticStudio 的 LDE：读镜头的地方都不用区分结构。只有厚度行的镜头不用同步。
        Make lens.surfaces and the environment hold the current configuration, as OpticStudio's LDE does."""
        lens = self.lens
        if lens.plain_configurations:
            self._view = None
            return
        view = self._configured(self.config)
        for s, v in zip(lens.surfaces, view.surfaces):
            s.curvature, s.conic, s.thickness = v.curvature, v.conic, v.thickness
            s.semi_diameter, s.mech_semi_diameter = v.semi_diameter, v.mech_semi_diameter
            s.semi_fixed, s.mech_fixed = v.semi_fixed, v.mech_fixed
            s.params.update(v.params)
            if s.material != v.material:
                s.material = v.material
        lens.environment = view.environment
        self._view = view

    def _lens_view(self):
        """建系统用的镜头：当前结构解析后的那份。/ The lens systems are built from: the current configuration, resolved."""
        if self.lens.plain_configurations:
            return self.lens
        if self._view is None:
            self._sync()
        return self._view

    def _admit(self, medium, spec, wavelength: float) -> None:
        """材料路径已准入，或这一 (材料, 波长) 建立时经 OpticStudio INDX 确认过，才允许参与追迹。"""
        # 反射面没有自己的折射率，入射侧的材料由入射侧那一面准入
        if medium.reflect:
            return
        path = medium.path(self.lens.environment)
        if path not in admitted_paths() and (spec, wavelength) not in self.confirmed and self.standalone:
            self.unverified_paths.add(path)
            return
        if path not in admitted_paths() and (spec, wavelength) not in self.confirmed:
            raise _unsupported(f"material path {path} ({spec}) at {wavelength} µm is not reconciled with OpticStudio INDX yet; "
                               "run saos.rtc_golden for it or use OpticStudio")

    def _grin_index(self, surface, wave):
        profile = _material_call(grin.profile, surface, wave, self._catalog().folder, self.lens.gradium_file,
                                 environment=self._lens_view().environment)
        return float(grin.interface_index(profile, 0., 0., 0.))

    def _system(self, wave: int):
        from rtc.material import resolve
        from rtc.system import OpticalSystem

        key = (wave, self.config)
        if key not in self._systems:
            um = self.lens.active_wavelengths[wave - 1][0]
            self._lens_view()
            for s in self.lens.surfaces[1:]:
                if s.type in grin.KINDS:
                    continue
                self._admit(_material_call(resolve, s.material, self._catalog(), self.lens.catalogs), s.material, um)
            # 非主波长系统借主波长系统取光阑半径，免得每次各自重建一份
            primary = self._system(self.lens.primary_wave) if wave != self.lens.primary_wave else None
            self._systems[key] = _material_call(OpticalSystem, self._lens_view(), wavelength_um=um, config=self.config,
                                                glasses=self.glasses, media=self._media, primary=primary,
                                                allow_unverified=self.standalone)
        return self._systems[key]

    def _changed(self, edit: bool = True, *, new_chief: int | None = None) -> None:
        self._systems.clear()
        self._view = None
        if self.lens and self.lens.ray_aiming and self.lens.raw.get("RAIM", "").split()[-1:] == ["1"]:
            self.lens.pupil_shift_calibrated = False
            options = self.lens.pupil_shift[3:]
            self.lens.pupil_shift = (0., 0., 0., *options) if any(options) else ()
        if getattr(self, "_batch", False):
            # apply_values 里逐项改值时不重算，全部改完再算一次
            if edit:
                self._dirty = True
            return
        if self.lens is not None and (self.standalone or not self.lens.plain_configurations or any(s.solves for s in self.lens.surfaces)):
            if edit and self.standalone:
                self._dirty = True
            self._recompute(new_chief=new_chief)

    # ---- standalone：OpticStudio 会重算的量与来源记录

    def _need_lens(self):
        if self.lens is None:
            raise SaosError(ErrorCode.NO_LENS_LOADED, "the rtc instance holds no lens; build or load one first")
        return self.lens

    def _recompute(self, maxima: dict[int, float] | None = None, *, new_chief: int | None = None, from_file: bool = False) -> None:
        """按面序、同面按 LDE 列序更新求解；下游求解和自动半口径使用更新后的光路。"""
        lens = self.lens
        max_surfaces = [s.index for s in lens.surfaces if "semi_diameter" in s.solves and s.solves["semi_diameter"].kind == "Maximum"]
        if maxima is None and max_surfaces:
            maxima = dict.fromkeys(max_surfaces, 0.0)
            for config in range(1, lens.num_configs + 1):
                trial = copy.copy(self)
                trial.lens = copy.deepcopy(lens)
                trial.config, trial._systems, trial._view, trial.held = config, {}, None, {}
                trial._recompute({}, new_chief=new_chief, from_file=from_file and config == self.config)
                for i in max_surfaces:
                    maxima[i] = max(maxima[i], trial.lens.surface(i).semi_diameter)
        self._sync()
        if self.standalone:
            self.held.clear()
        cells = [(s, col) for s in lens.surfaces for col in sorted(s.solves, key=lde_solves.column_order)]
        # 同面曲率求解看到的是本次编辑后的材料；材料拾取本身只依赖前面材料。
        for surface, col in sorted(cells, key=lambda cell: cell[1] != "material"):
            solve = surface.solves[col]
            index = surface.index
            op = {"thickness": "THIC", "radius": "CRVT", "material": "GLSS", "semi_diameter": "SDIA", "conic": "CONN"}.get(col, "PRAM")
            par = int(col[3:]) if op == "PRAM" else 0
            if lens.cell(op, index, self.config, par) is not None:
                raise _unsupported(f"surface {index} has both a {solve.kind} solve and a multi-configuration {op} row")
            self.held[f"{index}.{col}"] = solve.kind
            issue = lde_solves.recompute_issue(lens, index, solve)
            if issue:
                if self.standalone:
                    raise _unsupported(f"surface {index} {col} {solve.kind}: {issue}")
                continue
            if solve.kind == "Maximum":
                if index in maxima:
                    surface.semi_diameter = maxima[index]
                    self._systems.clear()
                    self._view = None
                continue
            try:
                if solve.kind == "SurfacePickup" and (solve.source == 4 or (not solve.source and col == "semi_diameter")):
                    source = lens.surface(solve.reference)
                    if not source.semi_fixed and "semi_diameter" not in source.solves:
                        source.semi_diameter = self._automatic_sizes().get(source.index, 0.0)
                if solve.kind == "EdgeThickness" and not solve.zone and not surface.semi_fixed and "semi_diameter" not in surface.solves:
                    surface.semi_diameter = self._automatic_sizes()[index]
                steps = 0 if from_file else 20 if index == new_chief else 10
                value = lde_solves.evaluate(lens, self.config, index, col, solve, lambda: self._system(lens.primary_wave), chief_steps=steps)
                lde_solves.apply(surface, col, value)
            except (KeyError, ValueError, ZeroDivisionError, NotImplementedError) as exc:
                raise _unsupported(f"surface {index} {col} {solve.kind}: {exc}") from exc
            self._systems.clear()
            self._view = None
        if not self.standalone and not max_surfaces:
            return
        auto = [s for s in lens.surfaces if s.index > 0 and not s.semi_fixed and
                ("semi_diameter" not in s.solves or (s.solves["semi_diameter"].kind == "Maximum" and s.index not in maxima))]
        if not auto:
            return
        best = self._automatic_sizes()
        for surface in auto:
            surface.semi_diameter = best.get(surface.index, 0.0)
            if not surface.mech_fixed:
                surface.mech_semi_diameter = surface.semi_diameter
        self._systems.clear()
        self._view = None

    def _automatic_sizes(self):
        from rtc.trace import trace

        from saos.backend import rtc_lens

        lens = self.lens

        def rays(wave, hx, hy, px, py):
            try:
                return trace(self._system(wave), px, py, hx, hy)
            except NotImplementedError as exc:
                raise _unsupported(f"rtc: {exc}") from exc

        return rtc_lens.auto_semi_diameters(self._system(lens.primary_wave), lens, len(lens.active_wavelengths), rays)

    def carried_unread(self) -> list[str]:
        """读入的 .zmx 里原样带回的未知设置；处方建的镜头为空。
        Unknown settings carried over from the loaded .zmx. Empty for a lens built from a prescription."""
        from saos.backend import rtc_lens

        return rtc_lens.unread_settings(self._carried)

    def unverified(self) -> list[str]:
        """本镜头上与 OpticStudio 未完全对账的计算路径。
        Calculation paths on this lens that have not been fully reconciled with OpticStudio."""
        from rtc import geometry

        lens = self.lens
        if lens is None:
            return []
        out = [f"surface {s.index} {TYPE_NAMES[s.type]}: geometric trace reconciled, phase path unsupported"
               for s in lens.surfaces if s.type in ("FRESNELS", "XFRESNEL", "CFRESNEL", "GEN_FRES", "ABCDSURF")]
        posed = [s for s in lens.surfaces if s.has_pose]
        tilted_stop = (len(posed) == 1 and posed[0].is_stop and posed[0].type == "STANDARD"
                       and posed[0].curvature == 0 and posed[0].reverse_after and lens.aperture_type == "FLOA"
                       and lens.field_type == "ANGLE" and not math.isfinite(lens.surface(0).thickness)
                       and not np.any(lens.vignetting) and not any(s.mirror for s in lens.surfaces)
                       and lens.pupil_shift_calibrated and lens.raw.get("RAIM", "").split()[-1:] == ["1"]
                       and not any(lens.pupil_shift[3:]) and not lens.aiming_robust and not lens.aiming_enhanced)
        if lens.ray_aiming and posed and not tilted_stop:
            out.append("tilted/decentred ray aiming: local stop intercept residuals differ from OpticStudio")
        if self._virtual_float_stop():
            out.append("Float By Stop Size with virtual propagation before the stop: pupil calibration requires reconciliation")
        if lens.afocal_unit:
            out.append("afocal polychromatic FFT MTF and diffraction image sampling require reconciliation")
        if lens.apodization != "Uniform":
            out.append("apodized pupil: relative illumination requires reconciliation")
        if lens.ray_aiming and any(lens.pupil_shift[1:]) and not tilted_stop:
            out.append("field-scaled or transverse pupil shift or pupil compression with ray aiming")
        if lens.ray_aiming and (lens.aiming_robust or lens.aiming_enhanced):
            out.append("robust or enhanced ray aiming: recovery on difficult rays requires reconciliation")
        iterative = lens.ray_aiming and not (lens.direct_stop_aim or tilted_stop)
        if iterative and lens.ray_aiming == 2 and lens.aperture_type == "FLOA":
            out.append("iterative real ray aiming on a stop-defined aperture: ray intercept stopping residual")
        if not self.standalone:
            return out
        if math.isfinite(lens.surface(0).thickness) and (iterative or any(s.has_pose for s in lens.surfaces)):
            out.append("finite object with ray aiming or coordinate transforms")
        if any(s.semi_variable for s in lens.surfaces):
            out.append("光阑半口径内存变量：AD 与优化终点待对账，导出只保留固定数值")
        if iterative and lens.ray_aiming == 1:
            out.append("paraxial ray aiming")
        if iterative and not lens.pupil_shift_calibrated and lens.raw.get("RAIM", "").split()[-1:] != ["0"]:
            out.append("automatic pupil shift after lens edits requires recalibration")
        if iterative and lens.ray_aiming == 2 and any(s.mirror for s in lens.surfaces[1:]):
            out.append("mirrors with real ray aiming (rays match OpticStudio on the truth cases only)")
        for surface in lens.surfaces[1:]:
            shape = geometry.make(surface)
            if not shape.verified and surface.type != "FRESNELS":
                out.append(f"surface {surface.index} type {surface.type}")
        rotated_vignetting = any(v[-1] for v in lens.vignetting)
        if any(s.index > 0 and not s.semi_fixed for s in lens.surfaces) and (
                self._semi_sets_aperture() or (posed and not tilted_stop) or
                (rotated_vignetting and (lens.field_type == "OP2" or
                 (lens.field_type == "ANGLE" and lens.field_normalization == "rectangular")))):
            out.append(AUTO_SEMI)
        if any(any(v.kind == "MarginalRayHeight" and v.zone == 0 for v in s.solves.values()) for s in lens.surfaces):
            out.append("paraxial marginal ray height solves")
        out += [f"material path {path}" for path in sorted(self.unverified_paths)]
        if any(r.solve_code == lens.thermal_code for r in lens.mce):
            out.append("thermal pickups: rule fitted to OpticStudio 24.1 cells on Standard and Even Asphere surfaces (tests/fixtures/cases/thermal.json)")
        if self.handover is not None and not self.handover["agrees"]:
            out += [f"differs from OpticStudio at handover: {m}" for m in self.handover["mismatches"]]
            if not self.handover["rays_agree"]:
                out.append(f"traces differently from OpticStudio at handover: {self.handover['rays']}")
        return out

    def unreconciled(self, used) -> list[str]:
        """当前镜头上用到且未对账的操作数。/ Unreconciled operands used on this lens."""
        used = set(used)
        known = RECONCILED_OPERANDS | WAVE_ANALYSES
        lens = self.lens
        if lens and math.isfinite(lens.surface(0).thickness):
            known = known - {"GENC", "GENF"}
        if lens:
            if self._virtual_float_stop():
                known = known - {"EPDI", "ISFN", "WFNO", "EXPP", "EXPD"}
            wave_results = WAVE_ANALYSES | SAMPLED_MTF | {"RWCE", "RWCH", "RWRH", "STRH"}
            if used & wave_results and any(not it.shape.opd_supported for it in self._system(lens.primary_wave).items):
                known = known - wave_results
            if lens.ray_aiming == 2:
                known = known - WAVE_ANALYSES - SAMPLED_MTF - {"RWCE", "RWCH", "RWRH"}
            if lens.afocal_unit:
                known = known - (WAVE_ANALYSES - {"FFTMTF"}) - SAMPLED_MTF - {"RWCE", "RWCH", "RWRH"}
            types = {s.type.upper() for s in lens.surfaces}
            if types & {"ELLIGRAT", "ELLIGRA2", "VARLSGRT"}:
                known = known - {"EXPD"}
            if {"PARY", "PATY"}.intersection(used):
                system = self._system(lens.primary_wave)
                if (types & {"CONJUGAT", "ELLIGRAT", "VARLSGRT"} or
                        any(getattr(it.shape, "real_paraxial_operand", False) for it in system.items)):
                    known = known - {"PARY", "PATY"}
            posed = any(s.has_pose for s in lens.surfaces)
            if posed and not self._system(lens.primary_wave).posed_exit_probe:
                known = known - WAVE_ANALYSES - SAMPLED_MTF - {"EXPD", "RWCE", "RWCH", "RWRH"}
            if (not posed and lens.ray_aiming and not lens.direct_stop_aim and
                    (not lens.pupil_shift_calibrated or any(lens.pupil_shift[1:]) or lens.aiming_enhanced or lens.aiming_robust)):
                known = known - {"EXPP", "EXPD"}
            if (lens.aperture_type == "CONE" and math.isfinite(lens.surface(0).thickness)
                    and lens.apodization == "CosineCubed"):
                known = known - {"EXPD"}
        return sorted(used - known)

    def provenance(self, single: bool = False) -> dict[str, Any]:
        """脚本结果的来源记录：后端身份、未对账的计算路径、用到的未对账操作数；取走后清空操作数记录。single 为真时
        （结果只来自用到的这些操作数，例如 lens operand）另给 unverified_affecting：其中这个数实际依赖的路径。
        Provenance for a script result: backend identity, unreconciled paths, unreconciled operands used (then cleared).
        With single (the result comes from the operands used alone, as in lens operand) also unverified_affecting: the
        paths among them this number depends on."""
        used = self.take_used()
        out = {**self.identity(), "unverified": self.unverified(), "operands_unverified": self.unreconciled(used)}
        if single:
            out["unverified_affecting"] = self.affected_by(used)
        return out

    def affected_by(self, used) -> list[str]:
        """只由 used 这些操作数算出的数依赖本镜头的哪些未对账路径。每条路径默认影响所有数；只有证明过不依赖的才去掉，
        现在只有一条：全部是 SEMI_INDEPENDENT 里的操作数、且半口径不定孔径（不是 Float By Stop Size 配不固定的光阑半口径）
        时，自动半口径不算。脚本、分析和度量目录的结果依赖不可知，不用它。
        The unreconciled paths of this lens a number computed from the operands used alone depends on. Every path counts
        by default; one is dropped only where shown not to matter: automatic semi-diameters, for operands all in
        SEMI_INDEPENDENT on a lens whose semi-diameters do not set the aperture. Scripts, analyses and metrics, whose
        dependencies are unknown, do not use it."""
        paths = self.unverified()
        names = {str(n).upper() for n in used}
        if self.lens and any(s.has_pose for s in self.lens.surfaces) and set(self.unreconciled(names)) & {"EXPP", "EXPD"}:
            paths.append("tilted/decentred exit pupil: the parabasal construction is not reconciled")
        if AUTO_SEMI in paths and names and names <= SEMI_INDEPENDENT and not self._semi_sets_aperture():
            paths = [p for p in paths if p != AUTO_SEMI]
        return paths

    def _virtual_float_stop(self) -> bool:
        lens = self._need_lens()
        if lens.aperture_type != "FLOA":
            return False
        system = self._system(lens.primary_wave)
        return any(it.sign * it.thickness < 0 for it in system.items[:system.stop])

    def _semi_sets_aperture(self) -> bool:
        lens = self._need_lens()
        if lens.aperture_type != "FLOA":
            return False
        stop = next((s for s in lens.surfaces if s.is_stop), None)
        return stop is None or not stop.semi_fixed

    def take_used(self) -> frozenset[str]:
        """取走并清空自上次取走以来用到的操作数与测量名（含已对账的）。/ Take and clear the operands and measurements used since last taken."""
        used, self._used = frozenset(self._used), set()
        return used

    def note_used(self, names) -> None:
        """补记用到的操作数，给从缓存取回的结果用（kit.memo）。/ Record operands used, for results served from a cache (kit.memo)."""
        self._used.update(names)

    def optical_system(self, wave: int):
        """第 wave 个波长的 rtc 光学系统（材料已过准入），给 rtc.adtrace 这类直接用内核的探索代码。
        The rtc optical system of wavelength wave (materials admitted), for exploration code using the kernel directly."""
        return self._system(wave)

    # ---- Backend 接口

    def start(self) -> dict[str, Any]:
        return self.identity()

    def close(self) -> None:
        self._systems.clear()

    def identity(self) -> dict[str, Any]:
        import rtc

        return {"backend": "rtc", "version": rtc.__version__, "precision": "float64"}

    def healthy(self) -> bool:
        return True

    def load(self, path: Path) -> None:
        if not self.standalone:
            self.__init__(path, None, glass_dir=self.glasses.folder if self.glasses is not None else None,
                          freeze_solves=self.freeze_solves)
            return
        from rtc import zmx
        from rtc.material import MaterialInvalid, MaterialUnsupported

        from saos.backend import rtc_lens

        try:
            text = zmx.decode_zmx_bytes(Path(path).read_bytes())
            lens = zmx.parse_text(text, path=str(path))
        except OSError as exc:
            raise SaosError(ErrorCode.FILE_NOT_FOUND, f"cannot read {path}: {exc}") from exc
        except (MaterialInvalid, MaterialUnsupported) as exc:
            raise _unsupported(f"rtc cannot read the materials or environment of {path}: {exc}") from exc
        except (ValueError, NotImplementedError) as exc:
            raise _unsupported(f"rtc cannot read the lens data of {path}: {exc}") from exc
        self._adopt(lens)
        self.path, self._dirty, self._carried = Path(path), False, rtc_lens.carried_lines(text)

    def save_as(self, path: Path) -> None:
        if not self.standalone:
            raise _unsupported("rtc never writes lens files; push the values to OpticStudio with fast.push(ctx) and save there")
        self._write(Path(path))
        self.path, self._dirty = Path(path), False

    def _write(self, path: Path) -> None:
        """当前镜头连同评价函数写成 .zmx，不改 self.path。/ Write the lens with its merit function, leaving self.path alone."""
        from rtc.zmx import MFERow

        from saos.backend import rtc_lens, rtc_merit

        lens = self._need_lens()
        if not lens.plain_configurations:
            self._lens_view()
        lens.current_config = self.config
        lens.mfe = [MFERow(op=r.type, numbers=[] if r.type == "BLNK" else [*r.params[:6], r.target, r.weight, *r.params[6:8]], raw=line)
                    for r, line in zip(self.merit, rtc_merit.to_lines(self.merit))]
        rtc_lens.write(lens, path, carried=self._carried)

    def snapshot_to(self, path: Path) -> None:
        self._write(Path(path))

    def new_system(self) -> None:
        if not self.standalone:
            raise _unsupported("rtc only holds a copy of an OpticStudio lens")
        self.lens, self.path, self._dirty = None, None, False
        self.held, self._systems = {}, {}
        self.merit, self.material_vars, self._carried = [], {}, None

    def build(self, prescription: dict[str, Any]) -> None:
        """standalone：按规范化处方搭建镜头（rtc 复现不了或写不出的项一次全部列出，BACKEND_UNSUPPORTED）。"""
        if not self.standalone:
            raise _unsupported("an rtc copy cannot be rebuilt; build the lens on OpticStudio")
        from saos.backend import rtc_lens

        self._adopt(rtc_lens.from_prescription(prescription))
        if prescription.get("thermal"):
            self.make_thermal(prescription["thermal"]["temperatures"], prescription["thermal"]["housing_tce"])
        self.path, self._dirty, self._carried = None, True, None

    def native_file(self) -> Path | None:
        return self.path

    def needs_save(self) -> bool:
        return self._dirty

    def describe_model(self, folder: Path | None, prefix: str = "layout") -> dict[str, Any]:
        """rtc 实例上镜头的描述数据，字段与 ZosBackend.describe_model(None) 相同，供结构指纹、逐轮材料记录和镜头哈希用；
        unread 列出原样带回的未知设置。模型页的剖面图由后台进程用 viz 数据画（model_report.section_layout），这里不出图。
        The rtc instance's lens description with ZosBackend.describe_model(None)'s fields, for the structural fingerprint,
        per-round materials and the lens hash; unread lists unknown settings carried from the file. The daemon draws the
        model page's section from the viz data (model_report.section_layout); no pictures here."""
        if not self.standalone:
            raise _unsupported("model descriptions are measured on OpticStudio; open the lens in an OpticStudio instance for saos lens describe")
        if folder is not None:
            raise _unsupported("rtc writes no layout pictures; call describe_model(None) and draw the section with model_report.section_layout")
        lens = self._need_lens()
        info = self.system_info()
        surfaces = []
        for s in lens.surfaces:
            i = s.index
            surfaces.append({
                "index": i, "type": TYPE_NAMES.get(s.type.upper(), s.type), "comment": s.comment, "radius": self._radius(s),
                "thickness": lens.thickness(i, self.config), "material": self._material_text(s), "semi_diameter": s.semi_diameter,
                "mech_semi_diameter": s.mech_semi_diameter, "conic": self._conic(s), "is_stop": s.is_stop, "solves": self._solves(s),
                "material_source": self._material_source(s), "n": self._indices(i), "aperture": self._aperture_spec(s),
                "params": [{"par": n, "name": f"Par {n}", "value": v, "solve": s.solves[f"par{n}"].kind if f"par{n}" in s.solves else "Variable" if n in s.variable_params else "Fixed"}
                           for n, v in sorted(s.params.items()) if v],
                "tilt_decenter": self._tilt_decenter(s), "coating": s.coating,
                "global_vertex": self.global_matrix(i)[1].tolist() if i or math.isfinite(s.thickness) else None,
            })
        fields = info["fields"]
        pol = lens.polarization
        return {
            "backend": "rtc", "file": info["file"], "title": info["title"], "lens_units": "Millimeters", "aperture": info["aperture"],
            "apodization": {"type": lens.apodization, **({"factor": lens.apodization_factor} if lens.apodization == "Gaussian" else {})},
            "ray_aiming": {0: "Off", 1: "Paraxial", 2: "Real"}[lens.ray_aiming],
            "fields": {"type": fields["type"], "normalization": fields["normalization"],
                       "items": fields["items"]},
            "wavelengths": info["wavelengths"], "material_catalogs": list(lens.catalogs), "stop_surface": lens.stop_index,
            "polarization": {"unpolarized": pol.unpolarized, "jx": pol.jx, "jy": pol.jy, "x_phase": pol.x_phase, "y_phase": pol.y_phase,
                             "method": POLARIZATION_METHODS[f"{pol.axis}_axis"], "convert_thin_film_phase": pol.convert_phase},
            "coating_file": lens.coating_file,
            "environment": info["environment"], "configurations": self.configurations(), "unread": self.carried_unread(),
            "surfaces": surfaces, "layout": {},
        }

    def _solves(self, s) -> dict[str, str]:
        from rtc.material import Model

        i = s.index
        material = {"model": "MaterialModel", "substitute": "MaterialSubstitute"}.get(self.material_vars.get(i, {}).get("mode"))
        cell_solve = {"radius": self._surface_cell(i, "radius"), "thickness": self._surface_cell(i, "thickness")}
        names = {0: "Fixed", 1: "Variable", 2: "ConfigPickup", self.lens.thermal_code: "ThermalPickup"}
        return {"radius": names.get(cell_solve["radius"].solve_code) if cell_solve["radius"] else "Variable" if s.solve_radius == 1 else "Fixed",
                "thickness": (names.get(cell_solve["thickness"].solve_code) if cell_solve["thickness"] else
                              self.held.get(f"{i}.thickness") or ("Variable" if "VDSZ" in s.raw else "Fixed")),
                "material": material or ("MaterialModel" if isinstance(s.material, Model) else "Fixed"),
                "semi_diameter": "Variable" if s.semi_variable else "Fixed" if s.semi_fixed else "Automatic",
                "mech_semi_diameter": "Fixed" if s.mech_fixed else "Automatic",
                "conic": "Variable" if "VCON" in s.raw else "Fixed",
                **{col: solve.kind for col, solve in s.solves.items() if col in lde_solves.COLUMNS}}

    @staticmethod
    def _tilt_decenter(s):
        out = {}
        after = s.before.reverse() if s.before and s.reverse_after else s.after
        for side, spec in (("before", s.before), ("after", after)):
            if spec:
                for key, value in zip(("DecenterX", "DecenterY", "TiltX", "TiltY", "TiltZ"), spec.values()):
                    if value:
                        out[f"{side}_{key}"] = value
                out[f"{side}_order"] = "Tilt_Decenter" if spec.order else "Decenter_Tilt"
        if s.reverse_after:
            out["after_mode"] = "ReverseSurface"
        return out

    def _material_source(self, s) -> dict[str, Any]:
        from rtc.material import Model

        spec = s.material
        if s.type == "COORDBRK":
            return {"kind": "inherit"}
        if s.mirror:
            return {"kind": "mirror"}
        if spec is None:
            return {"kind": "none"}
        if isinstance(spec, Model):
            return {"kind": "model", "nd": spec.nd, "vd": spec.vd, "dpgf": spec.dpgf}
        name = s.glass.upper()
        catalogs = [c for c in self.lens.catalogs if any(g.name.upper() == name for g in self._glass_table(c))]
        return {"kind": "catalog", "name": name, "catalogs": catalogs, "status": self.glass_status(name, catalogs)}

    def medium_indices(self, ref: Any, wavelengths_um: list[float]) -> list[float]:
        """面后介质在任意波长的折射率，与 INDX 同一条材料路径，不改镜头的波长表。玻璃专家在 rtc 实例上取当前材料的坐标用；
        OpticStudio 那边只能临时改波长表再读 INDX。
        The index after a surface at any wavelengths, by INDX's material path, leaving the wavelength table alone."""
        from rtc.material import resolve

        view = self._lens_view()
        s = view.surface(self._incident_surface(self.lens.surfaces[self._index(ref)]).index)
        if s.type in grin.KINDS:
            return [self._grin_index(s, w) for w in wavelengths_um]
        medium = _material_call(resolve, s.material, self._catalog(), view.catalogs)
        env = s.local_environment or view.environment
        return [float(_material_call(medium.index, float(w), env, reference=view.environment)) for w in wavelengths_um]

    def _indices(self, index: int) -> list[float | None]:
        """面后介质在各波长的折射率（同 OpticStudio 的 INDX）；算不出的波长为 None。"""
        out: list[float | None] = []
        for w in range(1, len(self.lens.active_wavelengths) + 1):
            try:
                out.append(float(self.operand("INDX", index, w, [])))
            except SaosError:
                out.append(None)
        return out

    def configurations(self) -> dict[str, Any]:
        """多重结构，形式同 ZosBackend.configurations。/ Multi-configuration data, shaped as ZosBackend.configurations."""
        lens = self.lens
        count = self.configuration_count()
        if not lens.plain_configurations:
            from rtc import thermal

            thermal.refresh(lens)
        names = {0: "Fixed", 1: "Variable", 2: "ConfigPickup", lens.thermal_code: "ThermalPickup"}
        operands = []
        per_config = [lens.operand_cells(c) for c in range(1, count + 1)]
        for j, cells in enumerate(zip(*per_config), 1):
            op, surface, par = cells[0].op, cells[0].surface, cells[0].param
            if op == "MOFF":
                continue
            if op == "GLSS":
                values: list[Any] = [cell.text for cell in cells]
            elif op == "THIC":
                values = [lens.thickness(surface, c) for c in range(1, count + 1)]
            else:
                values = [cell.value for cell in cells]
            params = [] if op in ("TEMP", "PRES") else [surface, par] if op == "PRAM" else [surface]
            operands.append({"row": j, "type": op, "params": params, "values": values,
                             "solves": [names.get(cell.solve_code, str(cell.solve_code)) for cell in cells]})
        return {"count": count, "current": self.config, "operands": operands}

    def _config_row(self, row: int) -> tuple[str, int, int]:
        keys = self.lens.row_keys()
        if not 1 <= row <= len(keys):
            raise SaosError(ErrorCode.BAD_ARGS, f"multi-configuration row {row} out of range 1–{len(keys)}")
        return keys[row - 1]

    def _config_cell(self, name: str):
        """config.<c>.<r> 的单元格。/ The cell of config.<c>.<r>."""
        config, row = (int(v) for v in name.split("."))
        if not 1 <= config <= self.configuration_count():
            raise SaosError(ErrorCode.BAD_ARGS, f"configuration {config} out of range 1–{self.configuration_count()}")
        cells = self.lens.operand_cells(config)
        if not 1 <= row <= len(cells):
            raise SaosError(ErrorCode.BAD_ARGS, f"multi-configuration row {row} has no cell in configuration {config}")
        return cells[row - 1]

    def config_cell_target(self, key: str) -> tuple[int, str]:
        """变量键 config.<c>.<r> 对应的 (面号, 面参数)，优化器按它定差分步长。"""
        _, config, row = key.split(".")
        op, surface, par = self._config_row(int(row))
        name = {"CRVT": "curvature", "THIC": "thickness", "CONN": "conic", "SDIA": "semi_diameter", "MCSD": "semi_diameter", "PRAM": f"par{par}"}.get(op)
        if name is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"multi-configuration row {row} ({op}) cannot be a variable on rtc")
        return surface, name

    def _surface_cell(self, surface: int, param: str):
        """这个面参数在当前结构的单元格；没有这一行时为 None。"""
        from saos.lensdata import PAR_RE

        lens = self.lens
        if not lens.mce:
            return None
        match = PAR_RE.match(param)
        if match:
            return lens.cell("PRAM", surface, self.config, int(match.group(1)))
        op = {"radius": "CRVT", "curvature": "CRVT", "thickness": "THIC", "conic": "CONN", "semi_diameter": "SDIA",
              "mech_semi_diameter": "MCSD", "material": "GLSS"}.get(param)
        return lens.cell(op, surface, self.config) if op else None

    def vary_config(self, rows: list[int], configs: list[int] | None, on: bool) -> dict[str, str]:
        """把多重结构的格设为变量或固定，同 ZosBackend.vary_config。热跟随格设固定时留下现在的值。
        Make cells variable or fixed, as ZosBackend.vary_config; a thermal cell made fixed keeps its current value."""
        lens = self._designing("saos opt vary")
        count = self.configuration_count()
        configs = configs or list(range(1, count + 1))
        bad = [c for c in configs if not 1 <= c <= count]
        if count < 2 or bad:
            raise SaosError(ErrorCode.BAD_ARGS, f"multi-configuration configurations 1–{count} (at least 2 configurations); got {bad}")
        keys = [self._config_row(r) for r in rows]
        if on and (fixed := sorted({k[0] for k in keys} & {"TEMP", "PRES", "GLSS", "CHZN", "MOFF"})):
            raise SaosError(ErrorCode.BAD_ARGS, f"multi-configuration rows {fixed} cannot be variables on rtc")
        out = {}
        for r, (op, surface, par) in zip(rows, keys):
            for c in configs:
                cell = self._config_cell(f"{c}.{r}")
                if op == "THIC" and cell.pickup is not None:
                    raise _unsupported(f"multi-configuration row {r} configuration {c} is a thickness pickup; rtc varies plain cells only")
                if not lens.plain_configurations:
                    from rtc import thermal

                    thermal.refresh(lens)
                cell.solve = [1.0 if on else 0.0, *cell.solve[1:]] if cell.solve else [1.0 if on else 0.0, float(par), 0.0, 1.0, 1.0, 1.0, 0.0]
                cell.edited = True
                out[f"{r}.{c}"] = "Variable" if on else "Fixed"
        self._dirty = True
        self._changed()
        return out

    def make_thermal(self, temperatures: list[float], tce: float) -> dict[str, Any]:
        """结构 1 是现在的镜头，其余结构是给定温度下的热跟随（同 OpticStudio 的 Make Thermal，不需要启动它）。tce 是镜筒的
        膨胀系数（1e-6/K），写进所有面的 TCED。结果形式同 describe_model 的 configurations。
        Configuration 1 is the lens as it is, the others follow it thermally at the given temperatures, as OpticStudio's
        Make Thermal does, without starting it. tce is the barrel's expansion (1e-6/K), written to every surface's TCED."""
        from rtc import thermal
        from rtc.material import MaterialInvalid

        lens = self._designing("Make Thermal")
        # 单结构文件也可能带一行 MOFF（OpticStudio 的默认空行）
        if any(row.op != "MOFF" for row in lens.mce) or lens.num_configs > 1:
            raise _unsupported("the lens already has multi-configuration rows; Make Thermal needs a single configuration")
        # 在副本上生成并验证完才算数：任何一步失败，实例回到调用前的状态
        saved = self.config, self.held, self._dirty, set(self.unverified_paths)
        draft = copy.deepcopy(lens)
        draft.mce = []
        self.lens, self._view = draft, None
        self._systems.clear()
        try:
            thermal.make(draft, [float(t) for t in temperatures], float(tce))
            self.config = 1
            self.held = {k: v for k, v in self.held.items() if v != "MarginalRayHeight"}
            problems = self._file_problems()
            if not problems:
                self._changed()
                problems = self._system_problems()
            if problems:
                raise _unsupported("rtc cannot make this lens thermal: " + "; ".join(problems), problems)
            return self.configurations()
        except BaseException as exc:
            self.lens, self._view = lens, None
            self.config, self.held, self._dirty, self.unverified_paths = saved
            self._systems.clear()
            if isinstance(exc, (thermal.ThermalUnsupported, MaterialInvalid, ArithmeticError)):
                raise _unsupported(f"rtc: {exc}") from exc
            raise

    def metric_support(self, *, operand: str | None = None, analysis: str | None = None) -> str:
        if operand is not None and operand not in RAY_OPERANDS | SYSTEM_OPERANDS:
            return "unsupported"
        if analysis is not None and analysis not in self.analysis_types():
            return "unsupported"
        return "available"

    def analysis_types(self) -> list[str]:
        from rtc.analysis.wave_export import NAMES

        return list(NAMES)

    def analysis(self, name: str, settings: dict[str, Any], text_path: Path) -> dict[str, Any]:
        """在 rtc 计算 FFT PSF/MTF、像面波前或 Zernike 分析，返回数值及实际设置。
        Computes FFT PSF/MTF, wavefront maps or Zernike coefficients at the image."""
        from rtc.analysis import wave_export

        if name in wave_export.NAMES:
            self._need_lens()
            try:
                result, listing = wave_export.evaluate(name, _Source(self), settings)
            except NotImplementedError as exc:
                raise _unsupported(f"rtc: {exc}") from exc
            except (TypeError, ValueError) as exc:
                raise SaosError(ErrorCode.BAD_ARGS, f"{name}: {exc}") from exc
            if listing is not None:
                from tempfile import NamedTemporaryFile

                text_path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile("w", encoding="utf-8", dir=text_path.parent, delete=False) as target:
                    temporary = Path(target.name)
                    try:
                        target.write(listing)
                        target.close()
                        temporary.replace(text_path)
                    finally:
                        temporary.unlink(missing_ok=True)
            self._used.add(name.upper())
            if name in {"FftPsf", "FftMtf"}:
                if result["status"] != "ok":
                    self._used.add(f"{name} sampling")
                if not settings.get("Wavelength") and name == "FftPsf" and self.lens.aperture_type == "FNO":
                    self._used.add("FftPsf polychromatic grid availability with image-space F/#")
                if not settings.get("Wavelength") and name == "FftMtf" and self.lens.afocal_unit:
                    self._used.add("FftMtf afocal polychromatic modulation")
            return result
        raise _unsupported(f"rtc has no analysis {name}; available: {', '.join(self.analysis_types())}")

    def _mtf_series(self, fields: list[int], waves: list[int] | None, n: int, top: float, diffraction: bool):
        """FFT MTF 的曲线（OpticStudio 导出的形式：每个视场一条，y 为 Tangential、Sagittal），算不出的视场记进 problems。"""
        from rtc.psf import mtf_fft

        lens = self.lens
        system = self._system(lens.primary_wave)
        sx, sy = system._field_scale()
        unit = "deg" if lens.field_type in ("ANGLE", "OP4") else "mm"
        chosen = waves or list(range(1, len(lens.active_wavelengths) + 1))
        systems = [(self._system(w), 1.0 if waves else lens.active_wavelengths[w - 1][1]) for w in chosen]
        freq = np.linspace(0.0, top, 41) if top > 0 else None
        series, problems = [], []

        def curve(label: str, hx: float, hy: float, aberrated: bool) -> dict[str, Any]:
            nonlocal freq
            result = mtf_fft(systems, hx, hy, frequencies=freq, n=n, aberrated=aberrated)
            freq = result["frequency"]
            frequency_label = f"Angular Frequency in cycles per {lens.afocal_unit}" if lens.afocal_unit else "Spatial Frequency in cycles per mm"
            return {"description": label, "x_label": frequency_label, "x": [float(v) for v in freq],
                    "y": {"Tangential": [float(v) for v in result["tangential"]], "Sagittal": [float(v) for v in result["sagittal"]]}}

        if diffraction:
            try:
                series.append(curve("Diff. Limit", 0.0, 0.0, False))
            except (ValueError, NotImplementedError, FloatingPointError) as exc:
                problems.append({"part": "diffraction limit", "kind": "computation", "message": str(exc)})
        for f in fields:
            x, y, _ = lens.fields[f - 1]
            try:
                series.append(curve(f"Field: {x:.4f}, {y:.4f} ({unit})", x / sx if sx else 0.0, y / sy if sy else 0.0, True))
            except (ValueError, NotImplementedError, FloatingPointError) as exc:
                problems.append({"part": f"field {f}", "kind": "computation", "message": str(exc)})
        return series, problems

    def system_info(self) -> dict[str, Any]:
        lens = self._need_lens()
        from saos.prescription import AFOCAL_UNITS

        return {
            **self.identity(), "file": str(self.path) if self.path else None, "lens_units": "Millimeters", "title": lens.name,
            "mode": "sequential", "object_thickness": lens.surface(0).thickness,
            "aperture": {"type": APERTURE_NAMES[lens.aperture_type], "value": _aperture_value(lens),
                         "telecentric_object": lens.telecentric_object, "afocal_image": bool(lens.afocal_unit),
                         **({"afocal_units": AFOCAL_UNITS[lens.afocal_unit]} if lens.afocal_unit else {})},
            "fields": {"type": FIELD_NAMES.get(lens.field_type, lens.field_type),
                       "normalization": lens.field_normalization.capitalize(),
                       "items": [{"x": x, "y": y, "weight": w,
                                  "vignetting": dict(zip(("VDX", "VDY", "VCX", "VCY", "VAN"), vig))}
                                 for (x, y, w), vig in zip((rtc_lens.field_row(lens.field_type, *row) for row in lens.fields), lens.vignetting or [(0.0,) * 5] * len(lens.fields))]},
            "wavelengths": [{"um": um, "weight": w, "primary": k == lens.primary_wave} for k, (um, w) in enumerate(lens.active_wavelengths, 1)],
            "num_surfaces": len(lens.surfaces), "stop_surface": lens.stop_index,
            "environment": {"temperature": lens.environment.temperature, "pressure": lens.environment.pressure,
                            "adjust_index": lens.environment.adjust},
        }

    def surface_count(self) -> int:
        return len(self._need_lens().surfaces)

    def surfaces(self) -> list[dict[str, Any]]:
        self._need_lens()
        return [{"index": s.index, "type": s.type, "comment": s.comment, "radius": self._radius(s),
                 "thickness": self.lens.thickness(s.index, self.config), "material": self._material_text(s), "semi_diameter": s.semi_diameter,
                 "mech_semi_diameter": s.mech_semi_diameter, "conic": self._conic(s), "is_stop": s.is_stop, "solves": self._solves(s)} for s in self.lens.surfaces]

    @staticmethod
    def _radius(s) -> float:
        return math.inf if s.curvature == 0 else 1.0 / s.curvature

    @staticmethod
    def _conic(s) -> float:
        # 近轴面没有圆锥系数：ZOS-API 读作 inf、存盘为 0；按 OpticStudio 的读数给出，结构指纹才与批准记录一致
        return math.inf if s.type.upper() in rtc_lens.NO_CONIC_TYPES else s.conic

    @staticmethod
    def _material(s) -> str | dict[str, float]:
        """get_param 的材料值：目录牌号、空气空串，模型玻璃为 {nd, vd, dpgf}（与 ZOS 后端相同）。"""
        from rtc.material import Model

        spec = s.material
        if s.mirror:
            return "MIRROR"
        return {"nd": spec.nd, "vd": spec.vd, "dpgf": spec.dpgf} if isinstance(spec, Model) else s.glass

    @staticmethod
    def _material_text(s) -> str:
        """surfaces() 里的材料文字：模型玻璃写成 "MODEL nd vd dpgf"，调用方可以一律当字符串处理。"""
        from rtc.material import Model

        spec = s.material
        if s.mirror:
            return "MIRROR"
        return f"MODEL {spec.nd:.10g} {spec.vd:.10g} {spec.dpgf:.10g}" if isinstance(spec, Model) else s.glass

    def set_surface(self, index: int, param: str, value: Any) -> dict[str, Any]:
        self.set_param(f"{index}.{param}", value)
        return self.surfaces()[index]

    def operand(self, name: str, int1: int, int2: int, data: list[float]) -> float:
        """rtc 能算的操作数（RAY_OPERANDS、SYSTEM_OPERANDS），参数约定同 OpticStudio：光线类 Int1 = 面、Int2 = 波长、
        数据 = Hx、Hy、Px、Py；EFFL、PETZ 的 Int2 = 波长（0 为主波长）；TTHI 的 Int1、Int2 = 首末面；INDX 的 Int1 = 面、
        Int2 = 波长；SSAG 的 Int1 = 面，数据 = X、Y；rtc.registry 登记的操作数按各自的说明。其余报 BACKEND_UNSUPPORTED。
        The operands rtc computes, with OpticStudio's argument conventions (rtc.registry operands as each documents);
        others raise BACKEND_UNSUPPORTED."""
        from rtc import firstorder
        from rtc.operands import Operands

        lens = self._need_lens()
        op = str(name).upper()
        if op not in RAY_OPERANDS and op not in SYSTEM_OPERANDS:
            raise _unsupported(f"rtc does not compute operand {op}; it has {sorted(RAY_OPERANDS | SYSTEM_OPERANDS)}. "
                               "Measure other operands on an OpticStudio instance")
        self._used.add(op)

        def wave(w: int) -> int:
            w = int(w) or lens.primary_wave
            if not 1 <= w <= len(lens.active_wavelengths):
                raise SaosError(ErrorCode.BAD_ARGS, f"{op}: wavelength {w} out of range 1–{len(lens.active_wavelengths)}")
            return w

        try:
            if op in RAY_OPERANDS:
                return self._ray_operand(op, int(int1), wave(int2), list(data))
            primary = self._system(lens.primary_wave)
            if op == "EFFL":
                return firstorder.effl(self._system(wave(int2)))
            if op == "WFNO":
                return firstorder.wfno(primary)
            if op == "ISFN":
                return firstorder.isfn(primary)
            if op == "TOTR":
                return firstorder.totr(primary)
            if op == "TTHI":
                return firstorder.tthi(lens, int1, int2, self.config)
            if op == "EPDI":
                return firstorder.entrance_pupil_diameter(primary)
            if op == "ENPP":
                return firstorder.entrance_pupil_position(primary)
            if op == "EXPP":
                return float(Operands(primary).expp())
            if op == "EXPD":
                return float(Operands(primary).expd())
            if op == "PETZ":
                return firstorder.petzval_radius(self._system(wave(int2)))
            if op == "PETC":
                radius = firstorder.petzval_radius(self._system(wave(int2)))
                return 1.0 / radius if radius else 0.0
            if op in SEIDEL_OPERANDS:
                return self._seidel_operand(op, int(int1), wave(int2))
            if op in ("PARY", "PATY"):
                return self._paraxial_operand(op, int(int1), wave(int2), list(data))
            if op == "INDX":
                if int(int1) == 0:
                    return 1.0
                system = self._system(wave(int2))
                return abs(float(next(it.n_after for it in system.items if it.index == int(self._index(int(int1))))))
            if op == "SSAG":
                x, y = (list(data) + [0.0, 0.0])[:2]
                value = self.sag(self._index(int(int1)), float(x), float(y))
                if value is None:
                    raise SaosError(ErrorCode.BAD_ARGS, f"SSAG: surface {int1} has no sag at ({x}, {y})")
                return value
            if op == "CONF":
                self.select_configuration(int(int1))
                return 0.0
            if op in REGISTERED_OPERANDS:
                return rtc_registry.OPERANDS.evaluate(op, _Source(self), int1, int2, data)
        except NotImplementedError as exc:
            raise _unsupported(f"rtc: {exc}") from exc
        except (ValueError, ZeroDivisionError) as exc:
            raise SaosError(ErrorCode.BAD_ARGS, f"{op}: {exc}") from exc
        raise AssertionError(op)

    def _seidel_table(self, wave: int):
        """第 wave 个波长的逐面 Seidel 系数；有两个以上波长时用最短、最长波长填初级色差两列。"""
        from rtc.seidel import seidel

        lens = self._need_lens()
        order = sorted(range(1, len(lens.active_wavelengths) + 1), key=lambda w: lens.active_wavelengths[w - 1][0])
        ends = (self._system(order[0]), self._system(order[-1])) if len(order) > 1 else (None, None)
        return seidel(self._system(wave), *ends)

    def _seidel_operand(self, op: str, surf: int, wave: int) -> float:
        table = self._seidel_table(wave)
        column = table.waves()[SEIDEL_OPERANDS[op]]
        if surf == 0:
            if op == "DIST":
                return self._total_distortion(wave)
            return float(column.sum())
        index = int(self._index(surf))
        if index not in table.surfaces:
            raise SaosError(ErrorCode.BAD_ARGS, f"{op}: surface {surf} out of range 1–{table.surfaces[-1]}")
        return float(column[table.surfaces.index(index)])

    def _total_distortion(self, wave: int) -> float:
        """OpticStudio 的 DIST(Int1=0)：最大视场处实际主光线与近轴主光线在像面的高度差，按近轴像高的百分比给出；
        Int1≥1 的逐面 DIST 是波数 W311，两者单位不同（2026-11-10 与 OpticStudio 实测：-0.020651123 对 0.153819723）。
        OpticStudio's DIST(Int1=0): the real chief ray's image height minus the paraxial one, as a percentage of the
        paraxial height; a surface's DIST is the wavefront W311 instead."""
        from rtc.seidel import paraxial
        from rtc.trace import trace

        system = self._system(wave)
        _, chief = paraxial(system, self._field_fraction(system, 1.0))
        k = len(system.items) - 1
        paraxial_height = float(chief[k][0])
        if abs(paraxial_height) < 1e-15:
            return 0.0
        block = trace(system, [0.0], [0.0], 0.0, 1.0)
        if int(block.error[0]) != 0 or int(block.vig[0]) != 0:
            raise SaosError(ErrorCode.BAD_ARGS, "DIST: the chief ray at the maximum field does not reach the image")
        return 100.0 * (float(block.y[0, k]) - paraxial_height) / paraxial_height

    @staticmethod
    def _field_fraction(system, hy: float) -> float:
        """归一化视场 Hy 相当于最大径向视场的几分之几。径向归一化下就是 Hy；矩形归一化的 Hy 按 y 方向的最大视场计，
        而 rtc.seidel 的近轴主光线按最大径向视场发射，两者要换算，否则与追迹用的 Hy 不是同一个视场。"""
        from rtc.seidel import max_field

        top = max_field(system)
        return float(hy) * system._field_scale()[1] / top if top else 0.0

    def _paraxial_operand(self, op: str, surf: int, wave: int, data: list[float]) -> float:
        """PARY、PATY：近轴光线在面 surf 处的 y 高度、面后的 y 斜率。特殊面的有限高度光线逐面追迹。"""
        from rtc.seidel import paraxial

        system = self._system(wave)
        hx, hy, px, py = (list(data) + [0.0] * 4)[:4]
        index = int(self._index(surf))
        k = next((k for k, it in enumerate(system.items) if it.index == index), None)
        if k is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"{op}: paraxial rays start at surface 1, got {surf}")
        if any(getattr(it.shape, "real_paraxial_operand", False) for it in system.items[:k+1]):
            from rtc.analysis.cardinal import paraxial_ray

            return float(paraxial_ray(system, index, hx, hy, px, py)[op])
        mixed = not system.has_pose and any(it.type in ("CONJUGAT", "ELLIGRAT", "VARLSGRT") for it in system.items[:k + 1])
        if system.consider_breaks or mixed:
            from rtc.seidel import launch, max_field

            top = max_field(system)
            scales = system._field_scale()
            xy, slopes = [], []
            for field, scale, pupil in zip((hx, hy), scales, (px, py)):
                (h, u), (hbar, ubar) = launch(system, field * scale / top if top else 0.0)
                xy.append(pupil * h + hbar)
                slopes.append(pupil * u + ubar)
            path = system.paraxial_path(xy, slopes, k, real_surfaces=mixed)
            return float(path[-1][1 if op == "PARY" else 3])
        marginal, chief = paraxial(system, self._field_fraction(system, hy))
        column = 0 if op == "PARY" else 2
        return float(py * marginal[k][column] + chief[k][column])

    def seidel(self, wave: int = 0) -> dict[str, Any]:
        """逐面三阶像差（波数），形式同 Backend.seidel，另有初级色差两列 W020、W111（最短与最长波长之间，只有一个波长时
        为 0）和拉氏不变量。按 Welford 的定义实现（rtc.seidel）；逐面数值与 OpticStudio 的 DIST/SPHA 等操作数一致
        （2026-11-10 实测 1.3e-15），totals 是各面之和，不是 DIST(Int1=0) 的畸变百分比。
        Per-surface third-order aberrations in waves, shaped like Backend.seidel, plus the primary colour columns W020 and W111
        (between the shortest and longest wavelength) and the Lagrange invariant. Surface values match OpticStudio's
        operands; totals are their sums, not DIST's percentage distortion."""
        from rtc.seidel import WAVES

        lens = self._need_lens()
        wave = int(wave) or lens.primary_wave
        if not 1 <= wave <= len(lens.active_wavelengths):
            raise SaosError(ErrorCode.BAD_ARGS, f"wavelength {wave} out of range 1–{len(lens.active_wavelengths)}")
        try:
            table = self._seidel_table(wave)
        except NotImplementedError as exc:
            raise _unsupported(f"rtc: {exc}") from exc
        self._used.add("SEIDEL")
        columns = table.waves()
        names = list(WAVES)
        return {"units": "waves", "wave": wave, "columns": names, "invariant": table.invariant,
                "surfaces": [{"surface": index, **{name: float(columns[name][k]) for name in names}} for k, index in enumerate(table.surfaces)],
                "totals": {name: float(columns[name].sum()) for name in names}}

    def _ray_operand(self, op: str, surf: int, wave: int, data: list[float]) -> float:
        from rtc.trace import trace

        hx, hy, px, py = (list(data) + [0.0] * 4)[:4]
        system = self._system(wave)
        block = trace(system, [px], [py], [hx], [hy])
        return self._ray_value(op, self._index(surf), system, block, 0, (hx, hy, px, py))

    def _ray_value(self, op: str, index: int, system, block, ray: int, coords: tuple) -> float:
        """已追迹光线块中第 ray 条光线在面 index 上的光线操作数；coords 为 (Hx, Hy, Px, Py)。"""
        from rtc.trace import launch

        if index < 1:
            raise SaosError(ErrorCode.BAD_ARGS, f"{op}: rays start at surface 1, got {index}")
        hx, hy, px, py = coords
        error = int(block.error[ray])
        if error and abs(error) <= index:
            how = "is totally internally reflected" if error < 0 else "misses"
            raise SaosError(ErrorCode.BAD_ARGS, f"{op}: the ray (Hx {hx}, Hy {hy}, Px {px}, Py {py}) {how} at surface {abs(error)}")
        k = block.surface_index.index(index)
        x, y, z = (float(v[ray, k]) for v in (block.x, block.y, block.z))
        l, m, n = (float(v[ray, k]) for v in (block.l, block.m, block.n))
        if op.startswith("RAG"):
            rotation, origin = system.global_matrix(index)
            if op[-1] in "XYZ":
                return float((rotation @ [x, y, z] + origin)["XYZ".index(op[-1])])
            return float((rotation @ [l, m, n])["ABC".index(op[-1])])
        values = {"REAX": x, "REAY": y, "REAZ": z, "REAR": math.hypot(x, y), "REAA": l, "REAB": m, "REAC": n,
                  # 手册：RANG 是相对该面局部 z 轴的光线角（弧度）
                  "RANG": math.atan2(math.hypot(l, m), n)}
        if op not in ("RAID", "RAED"):
            return values[op]
        if op == "RAED":
            d = np.array([l, m, n])
        elif k > 0:
            d = np.array([block.l[ray, k - 1], block.m[ray, k - 1], block.n[ray, k - 1]])
        elif system.lens.ray_aiming == 0 or system.stop is None:
            try:
                d = np.asarray(launch(system, np.array([px]), np.array([py]), np.array([hx]), np.array([hy]))[3]).reshape(3)
            except NotImplementedError as exc:
                raise _unsupported(f"rtc: {exc}") from exc
        else:
            raise _unsupported("RAID at surface 1 with ray aiming needs the aimed launch direction, which rtc does not expose")
        if op == "RAID" and system.has_pose:
            d = system.items[k].relative_pose[:3, :3].T @ d
        _, zx, zy = system.items[k].shape.sag(np.array([x]), np.array([y]))
        normal = np.array([-float(np.asarray(zx).ravel()[0]), -float(np.asarray(zy).ravel()[0]), 1.0])
        return math.degrees(math.atan2(float(np.linalg.norm(np.cross(d, normal))), abs(float(d @ normal))))

    def sag(self, index: int, x: float, y: float) -> float | None:
        system = self._system(self._need_lens().primary_wave)
        item = next((it for it in system.items if it.index == int(index)), None)
        if item is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {index} out of range 1–{len(self.lens.surfaces) - 1}")
        z, _, _ = item.shape.sag(np.array([float(x)]), np.array([float(y)]))
        value = float(np.asarray(z, dtype=float).ravel()[0])
        return value if math.isfinite(value) else None

    def surface_aperture(self, index: int) -> dict[str, Any]:
        surfaces = self._need_lens().surfaces
        if not 0 <= int(index) < len(surfaces):
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {index} out of range 0–{len(surfaces) - 1}")
        return self._aperture_spec(surfaces[int(index)])

    def huygens(self, wave: int, pupil: int, image: int) -> Any:
        from rtc.analysis.huygens import field_image

        lens = self._need_lens()
        if wave not in range(len(lens.active_wavelengths)+1) or pupil not in (32, 64, 128, 256) or image not in (32, 64, 128, 256, 512):
            raise SaosError(ErrorCode.BAD_ARGS, "invalid Huygens wavelength or sampling")
        source = _Source(self)

        class Session:
            closed = False

            def psf(session, field, delta_um):
                if session.closed:
                    raise SaosError(ErrorCode.BAD_ARGS, "the Huygens PSF session has been closed")
                try:
                    delta = float(delta_um)
                    if not math.isfinite(delta) or delta <= 0:
                        raise ValueError("positive finite Huygens pixel pitch required")
                    values, pitch = field_image(source, wave, check_field(field), pupil, image, delta)
                except NotImplementedError as exc:
                    raise _unsupported(f"rtc: {exc}") from exc
                except (TypeError, ValueError) as exc:
                    raise SaosError(ErrorCode.BAD_ARGS, str(exc)) from exc
                self._used.add("HUYGENS")
                return values, pitch, pitch

            def close(session):
                session.closed = True

        return Session()

    def wavefront_rms(self, wave: int, fields: list[int | tuple[float, float]]) -> list[float | None]:
        """像面波前的 RMS（波），用 Standard Zernike 分析的光线积分，剔除平移和倾斜。
        RMS in waves from integration of the rays in the Standard Zernike analysis, with piston and tilt removed."""
        from rtc.analysis.wavefront import samples, untilted

        lens = self._need_lens()
        if not 1 <= int(wave) <= len(lens.active_wavelengths):
            raise SaosError(ErrorCode.BAD_ARGS, f"wavelength {wave} out of range 1–{len(lens.active_wavelengths)}")
        system = self._system(int(wave))
        sx, sy = self._system(lens.primary_wave)._field_scale()
        self._used.add("WAVEFRONT_RMS")
        out: list[float | None] = []
        for field in fields:
            field = check_field(field)
            if isinstance(field, int):
                if field > len(lens.fields):
                    raise SaosError(ErrorCode.BAD_ARGS, f"field {field} out of range 1–{len(lens.fields)}")
                fx, fy = lens.fields[field - 1][:2]
            else:
                fx, fy = field
            if (fx and not sx) or (fy and not sy):
                raise _unsupported(f"rtc: field ({fx}, {fy}) cannot be normalised because the lens's fields have no extent in that "
                                   "direction; add the field to the lens")
            try:
                x, y, opd = samples(system, fx / sx if sx else 0.0, fy / sy if sy else 0.0, WAVEFRONT_GRID, experimental=True)
                mask = np.isfinite(opd)
                rms = float(np.std(untilted(x[mask], y[mask], opd[mask])))
            except NotImplementedError as exc:
                raise _unsupported(f"rtc: {exc}") from exc
            except ValueError:
                out.append(None)
                continue
            out.append(rms)
        return out

    def global_matrix(self, index: int):
        """局部面坐标到全局参考面的旋转和平移。"""
        try:
            return self._system(self._need_lens().primary_wave).global_matrix(int(index))
        except ValueError as exc:
            raise SaosError(ErrorCode.BAD_ARGS, str(exc)) from exc

    def quick_focus(self) -> dict[str, Any]:
        """按 RMS 光斑半径调整像面前一面的厚度（全部视场与波长按权重，各视场以自身质心为参考），与 ZOS 后端调的是同一个厚度。
        像面前是均匀介质时光线是直线，RMS² 对厚度改变量是二次函数，极小值有闭式解；像面弯曲时再迭代至多 5 次。光瞳采样与
        OpticStudio 的 Quick Focus 不同，未对账。
        Adjust the thickness before the image for the smallest RMS spot radius over every field and wavelength (weighted,
        each field about its own centroid); closed form per step for straight rays, up to 5 steps for a curved image."""
        from rtc.trace import trace

        from saos.lensdata import pupil

        lens = self._need_lens()
        index = len(lens.surfaces) - 2
        if f"{index}.thickness" in self.held:
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"surface {index} thickness is held by a {self.held[f'{index}.thickness']} solve")
        cell = self._surface_cell(index, "thickness")
        if (cell is None or cell.solve_code not in (0, 1)) and any(r.op == "THIC" and r.surface == index for r in lens.mce):
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"surface {index} thickness comes from a multi-configuration row")
        before = lens.thickness(index, self.config)
        self._used.add("QUICK_FOCUS")
        grid = np.asarray(pupil(21), dtype=float)
        sx, sy = self._system(lens.primary_wave)._field_scale()
        for _ in range(5):
            num = den = 0.0
            for fx, fy, fw in lens.fields:
                hx, hy = (fx / sx if sx else 0.0), (fy / sy if sy else 0.0)
                pos, slope, weight = [], [], []
                for w, (_, ww) in enumerate(lens.active_wavelengths, start=1):
                    block = trace(self._system(w), grid[:, 0], grid[:, 1], hx, hy)
                    ok = (block.error == 0) & (np.abs(block.n[:, -2]) > 1e-12)
                    pos.append(np.column_stack([block.x[ok, -1], block.y[ok, -1]]))
                    slope.append(np.column_stack([block.l[ok, -2] / block.n[ok, -2], block.m[ok, -2] / block.n[ok, -2]]))
                    weight.append(np.full(int(ok.sum()), float(ww)))
                p, u, wt = np.vstack(pos), np.vstack(slope), np.concatenate(weight)
                if wt.sum() <= 0:
                    continue
                wt = wt / wt.sum()
                dp = p - (wt[:, None] * p).sum(axis=0)
                du = u - (wt[:, None] * u).sum(axis=0)
                num += fw * float((wt[:, None] * dp * du).sum())
                den += fw * float((wt[:, None] * du * du).sum())
            if den <= 0.0:
                raise SaosError(ErrorCode.BAD_ARGS, "no rays reach the image surface, so there is no focus to find")
            shift = -num / den
            surface = lens.surface(index)
            surface.thickness += shift
            if cell is not None:
                cell.value, cell.edited = surface.thickness, True
            self._changed()
            if abs(shift) <= 1e-9 * max(1.0, abs(surface.thickness)):
                break
        return {"surface": index, "thickness_before": before, "thickness_after": lens.thickness(index, self.config), "backend": "rtc"}

    # ---- 设计阶段：变量、评价函数与优化

    def _designing(self, what: str):
        if not self.standalone:
            raise _unsupported(f"{what} runs on the rtc instance (saos daemon start --backend rtc) or on OpticStudio, not on an rtc copy")
        return self._need_lens()

    def variables(self) -> list[str]:
        """当前的变量（get_param 的键），按面序：曲率、厚度、圆锥、Par 列、格点、模型玻璃的 nd 与 vd。换料变量不在其中。
        The current variables as get_param keys, in surface order; substituted materials are not among them."""
        lens = self._designing("variables")
        out = []
        for s in lens.surfaces:
            i = s.index
            if s.solve_radius == 1:
                out.append(f"{i}.curvature")
            if "VDSZ" in s.raw:
                out.append(f"{i}.thickness")
            if "VCON" in s.raw:
                out.append(f"{i}.conic")
            if s.semi_variable:
                out.append(f"{i}.semi_diameter")
            out += [f"{i}.par{n}" for n in sorted(s.variable_params)]
            out += [f"{i}.grid{n}" for n in sorted(s.variable_grid)]
            if self.material_vars.get(i, {}).get("mode") == "model":
                out += [f"{i}.nd", f"{i}.vd"]
        per_config = [lens.operand_cells(c) for c in range(1, self.configuration_count() + 1)]
        for j, cells in enumerate(zip(*per_config), 1):
            out.extend(f"config.{cell.config}.{j}" for cell in cells if cell.solve_code == 1)
        return out

    def vary(self, surface: int, param: str, on: bool, mode: str | None = None, catalog: str | None = None) -> str:
        from saos.lensdata import GRID_RE, PAR_RE

        lens = self._designing("saos opt vary")
        grid = GRID_RE.fullmatch(param)
        if param not in ("radius", "curvature", "thickness", "conic", "material", "semi_diameter") and not (PAR_RE.match(param) or grid):
            raise SaosError(ErrorCode.BAD_ARGS, "variable parameters are radius, curvature, thickness, conic, par<N>, grid<N>, material "
                            "or the semi_diameter of a floating stop")
        image = len(lens.surfaces) - 1
        if not (0 < surface < image or (surface == 0 and param == "thickness")):
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} {param} cannot be a variable")
        s = lens.surface(surface)
        name = "radius" if param == "curvature" else param
        if on and rtc_lens.lacks_column(s.type, name):
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} ({TYPE_NAMES.get(s.type, s.type)}) has no {name}")
        if on and f"{surface}.{name}" in self.held:
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} {name} is held by a {self.held[f'{surface}.{name}']} solve")
        cell = self._surface_cell(surface, param)
        if cell is not None and cell.op != "GLSS":
            # 多重结构行盖住了 LDE 的格：变量要设在单元格上
            if cell.solve_code not in (0, 1):
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} {name} follows configuration {cell.source_config} in configuration {self.config}; "
                                f"select configuration {cell.source_config} to make it a variable")
            cell.solve = [1.0 if on else 0.0, *cell.solve[1:]]
            cell.edited = True
            self._dirty = True
            return "Variable" if on else "Fixed"
        if param == "material":
            if on and cell is not None and cell.solve_code not in (0, 1):
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} material follows configuration {cell.source_config}")
            out = self._vary_material(s, on, mode, catalog)
        elif param == "semi_diameter":
            if on and (lens.aperture_type != "FLOA" or not s.is_stop or s.semi_diameter <= 0):
                raise SaosError(ErrorCode.BAD_ARGS, "semi_diameter 变量仅用于 Float By Stop Size 的光阑，数值必须大于零")
            s.semi_variable, s.semi_fixed = bool(on), True
        elif grid:
            n = int(grid[1])
            row = self._grid_node(s, n)
            if on and row[4]:
                raise SaosError(ErrorCode.BAD_ARGS, f"grid node {n} is marked invalid")
            if on:
                s.variable_grid.add(n)
            else:
                s.variable_grid.discard(n)
        elif name == "radius":
            s.solve_radius = 1 if on else 0
        elif param == "thickness":
            if on and not math.isfinite(s.thickness):
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} thickness is infinite and cannot be a variable")
            if on:
                s.raw["VDSZ"] = "VDSZ 0 0"
            else:
                s.raw.pop("VDSZ", None)
        elif param == "conic":
            if on:
                s.raw["VCON"] = "VCON"
            else:
                s.raw.pop("VCON", None)
        else:
            n = int(PAR_RE.match(param).group(1))
            if s.type.upper() == "STANDARD":
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface} is Standard and has no {param}")
            if on:
                s.variable_params.add(n)
            else:
                s.variable_params.discard(n)
        self._dirty = True
        return out if param == "material" else ("Variable" if on else "Fixed")

    def _vary_material(self, s, on: bool, mode: str | None, catalog: str | None) -> str:
        """模型玻璃（nd、νd 可变，起点取目录玻璃的 nd、νd）或目录内替换（只在 Hammer、全局搜索里换）。同 ZosBackend._vary_material。"""
        from rtc.material import Model, as_model

        if not on:
            self.material_vars.pop(s.index, None)
            return "MaterialModel" if isinstance(s.material, Model) else "Fixed"
        if mode == "model" and any(r.op == "GLSS" and r.surface == s.index for r in self.lens.mce):
            raise _unsupported(f"surface {s.index} has GLSS rows; a model glass cannot follow them on rtc")
        if mode not in MATERIAL_MODES:
            raise SaosError(ErrorCode.BAD_ARGS, f"material needs --mode {' or '.join(MATERIAL_MODES)}")
        if s.material is None:
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {s.index} has no glass (air); set a material before making it vary")
        if mode == "model":
            if not isinstance(s.material, Model):
                spec = _material_call(as_model, s.material, self._catalog(), self.lens.catalogs)
                self._set_material(s, Model(spec.nd, spec.vd, 0.0))
                self._changed()
            self.material_vars[s.index] = {"mode": "model"}
            return "MaterialModel"
        if isinstance(s.material, Model):
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {s.index} has a model glass; set a catalog glass before substitution")
        name = (catalog or "").upper()
        self._use_catalog(name)
        self.material_vars[s.index] = {"mode": "substitute", "catalog": name}
        return "MaterialSubstitute"

    # 面型的 SurfaceType 名（ZosBackend.change_surface_type 的返回值）
    SURFACE_TYPES = {"STANDARD": "Standard", "EVENASPH": "EvenAspheric", **rtc_lens.SURFACE_TYPES}

    def change_surface_type(self, index: int, surface_type: str) -> str:
        """更换面型并恢复目标面参数的默认值。
        Switch surface type and reset its parameter columns to their defaults."""
        from saos.backend import rtc_lens

        lens = self._designing("changing a surface type")
        if isinstance(index, bool) or not isinstance(index, int) or not 1 <= index < len(lens.surfaces) - 1:
            raise SaosError(ErrorCode.BAD_ARGS, f"only surfaces 1–{len(lens.surfaces) - 2} can change type, got {index!r}")
        kind = rtc_lens.TYPES.get(rtc_lens._type_key(str(surface_type)))
        s = lens.surface(index)
        if s.mirror and kind not in MIRROR_TYPES:
            raise _unsupported(f"surface {index} is a mirror; reconciled mirror types: {sorted(MIRROR_TYPES)}")
        if kind not in self.SURFACE_TYPES or s.type.upper() not in self.SURFACE_TYPES:
            raise _unsupported(f"rtc switches among {sorted(self.SURFACE_TYPES.values())}; surface {index} is {s.type}, "
                               f"asked for {surface_type}")
        if kind != s.type.upper():
            if any(r.op == "CONN" and r.surface == index for r in lens.mce):
                raise _unsupported(f"surface {index} has CONN rows; change its type before adding them")
            if kind == "EVENASPH" and any(r.op == "PRAM" and r.surface == index for r in lens.mce):
                raise _unsupported(f"surface {index} already has PRAM rows")
            if kind in rtc_lens.SURFACE_TYPES and not lens.plain_configurations:
                raise _unsupported(f"surface {index}: thermal rows for {kind} have not been reconciled")
            from rtc import geometry

            candidate = replace(s, type=kind, grid=None, grid_records=[], variable_grid=set(), params=dict(rtc_lens.PARAM_DEFAULTS.get(kind, {})),
                                extra={}, variable_params=set(), raw={k: v for k, v in s.raw.items() if k not in ("FIMP", "XDAT")})
            if kind == "ZONEPLAT":
                candidate.params[3] = lens.wavelengths[lens.primary_wave-1][0]
            if kind == "BICONICZ":
                candidate.params[1] = 1. / s.curvature if s.curvature else 0.
            if kind in rtc_lens.PLANE_TYPES:
                candidate.curvature = 0.
            if kind in rtc_lens.NO_CONIC_TYPES:
                candidate.conic = 0.
            try:
                geometry.make(candidate).row()
                geometry.alternate_start([candidate if surf.index == index else surf for surf in lens.surfaces])
            except (NotImplementedError, ValueError) as exc:
                raise _unsupported(f"surface {index}: {exc}") from exc
            draft = copy.deepcopy(lens)
            draft.surfaces[lens.surfaces.index(s)] = candidate
            previous = self._dirty, dict(self.held), set(self.unverified_paths)
            self.lens = draft
            try:
                self._asphere_rows(index, kind)
                self._changed()
            except BaseException:
                self.lens, self._view = lens, None
                self._dirty, self.held, self.unverified_paths = previous
                self._systems.clear()
                raise
        return self.SURFACE_TYPES[kind]

    def _asphere_rows(self, index: int, kind: str) -> None:
        """热结构里换面型时同步 PRAM 行，系数才跟着温度走。/ Keep the PRAM rows in step, so the terms follow the temperature."""
        from rtc import thermal

        lens = self.lens
        if lens.plain_configurations:
            return
        if kind == "EVENASPH":
            if thermal.follows(lens, index):
                lens.surface(index).params = {n: 0.0 for n in range(1, thermal.ASPHERE_ROWS + 1)}
                thermal.add_asphere_rows(lens, index)
        else:
            thermal.drop_asphere_rows(lens, index)

    def set_solve(self, index: int, param: str, solve: dict[str, Any]) -> dict[str, Any]:
        """设置、替换或解除一个 LDE 求解，并回读类型。/ Replace one LDE solve and return its applied type."""
        lens = self._designing("set_solve")
        if not isinstance(solve, dict) or not isinstance(solve.get("type"), str) or not isinstance(param, str):
            raise SaosError(ErrorCode.BAD_ARGS, "set_solve requires a column and a solve with a type")
        kind = solve["type"]
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(lens.surfaces) - 1 or (index == 0 and param != "thickness"):
            raise SaosError(ErrorCode.BAD_ARGS, f"invalid solve surface {index}")
        s = lens.surface(index)
        if kind == "variable" and param == "material":
            raise SaosError(ErrorCode.BAD_ARGS, "make a material variable using model or substitute mode")
        if kind in ("fixed", "variable") and param not in s.solves:
            return {"type": self.vary(index, param, kind == "variable")}
        draft = copy.deepcopy(lens)
        old_held, old_dirty, old_material_vars = dict(self.held), self._dirty, copy.deepcopy(self.material_vars)
        self.lens = draft
        try:
            target = draft.surface(index)
            self.held.pop(f"{index}.{param}", None)
            target.solves.pop(param, None)
            if param == "radius":
                target.solve_radius = 0
            if kind in ("fixed", "variable"):
                actual = self.vary(index, param, kind == "variable")
            else:
                try:
                    native = lde_solves.from_spec(param, solve)
                except NotImplementedError as exc:
                    raise _unsupported(str(exc)) from exc
                except (KeyError, TypeError, ValueError) as exc:
                    raise SaosError(ErrorCode.BAD_ARGS, f"invalid {param} solve: {exc}") from exc
                self.vary(index, param, False)
                if param == "semi_diameter":
                    target.semi_fixed = False
                target.solves[param] = native
                actual = native.kind
            self._changed(new_chief=index if actual == "ChiefRayAngle" else None)
        except BaseException:
            self.lens, self.held, self._dirty, self.material_vars = lens, old_held, old_dirty, old_material_vars
            self._systems.clear()
            self._view = None
            raise
        if kind == "pickup":
            return {"type": actual, "surface": native.reference, "scale": native.scale, "offset": native.offset}
        return {"type": actual}

    def _glass_dir(self) -> Path:
        return Path(self._catalog().folder)

    def _glass_table(self, catalog: str) -> list:
        """目录的牌号表（saos.glasscat，取自 rtc 用的玻璃文件夹）；找不到或读不了时为空。"""
        from saos import glasscat

        key = catalog.upper()
        if key not in self._glass_tables:
            try:
                self._glass_tables[key] = glasscat.load_catalogs([catalog], self._glass_dir())
            except (OSError, ValueError):
                self._glass_tables[key] = []
        return self._glass_tables[key]

    def catalogs_in_use(self) -> list[str]:
        return list(self._need_lens().catalogs)

    def glass_status(self, name: str, catalogs: list[str]) -> str | None:
        for catalog in catalogs:
            for g in self._glass_table(catalog):
                if g.name.upper() == name.upper():
                    return g.status
        return None

    def substitute_catalog(self, catalog: str | None) -> str:
        """同 ZosBackend.substitute_catalog：指定的目录，否则成都光明在产目录（玻璃文件夹里有时），再否则全部在用目录。"""
        name = (catalog or "").upper()
        if not name and any(p.stem.upper() == DEFAULT_SUBSTITUTE_CATALOG for p in self._glass_dir().glob("*.[Aa][Gg][Ff]")):
            name = DEFAULT_SUBSTITUTE_CATALOG
        return name

    def catalog_has(self, name: str, catalog: str) -> bool | None:
        lens = self._need_lens()
        if not catalog or not name or not any(self.glass_status(name, [c]) is not None for c in lens.catalogs):
            return None
        table = self._glass_table(catalog)
        return None if not table else any(g.name.upper() == name.upper() for g in table)

    def _use_catalog(self, name: str) -> None:
        """替换只在在用目录里找牌号：不在就加进 GCAT（这是对镜头的改动）/ add the catalog to GCAT when not in use."""
        from saos.protocol import MaterialError

        lens = self.lens
        if not name or name in (c.upper() for c in lens.catalogs):
            return
        if not self._glass_table(name):
            raise MaterialError(ErrorCode.BAD_ARGS, f"cannot load glass catalog {name} from {self._glass_dir()}")
        lens.raw["GCAT"] = "GCAT " + " ".join([*lens.catalogs, name]) + " "
        self._systems.clear()
        self._dirty = True

    def _substitutes(self) -> dict[int, list[str]]:
        """换料变量的各面可换的牌号：所选目录（空为全部在用目录）里 n、V 离现在的玻璃最近的 SUBSTITUTE_NEIGHBOURS 种，含现在的。
        Per substituted surface, the glasses of its catalog nearest in n and V to the current one, the current one included."""
        from rtc.material import as_model

        from saos import glasscat

        out = {}
        for i, var in sorted(self.material_vars.items()):
            if var["mode"] != "substitute":
                continue
            s = self.lens.surface(i)
            spec = _material_call(as_model, s.material, self._catalog(), self.lens.catalogs)
            pool = [g for c in ([var["catalog"]] if var["catalog"] else self.lens.catalogs) for g in self._glass_table(c)]
            near = glasscat.nearest(spec.nd, spec.vd, pool, nd_tol=0.03, vd_tol=6.0, k=SUBSTITUTE_NEIGHBOURS)
            out[i] = list(dict.fromkeys([s.glass.upper(), *(g.name.upper() for _, g in near)]))
        return out

    def apply_values(self, values: dict[str, float]) -> None:
        """一次改多个参数、只重算一次（求解与自动半口径）；任何一项或重算失败时全部恢复，报 VALUE_NOT_APPLIED 或原错误。
        Set several parameters with one recomputation; on any failure everything is restored."""
        self._need_lens()
        before = {k: self.get_param(k) for k in values}
        state = self._dirty, {s.index: s.semi_fixed for s in self.lens.surfaces}
        self._batch = True
        self._edited_shapes = set()
        try:
            for key, value in values.items():
                self.set_param(key, value)
            for index in self._edited_shapes:
                self._validate_shape(self.lens.surface(index))
        except BaseException:
            self._restore(before, state)
            raise
        finally:
            self._edited_shapes.clear()
            self._batch = False
        try:
            self._changed()
        except SaosError as exc:
            self._restore(before, state)
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"the lens cannot be computed with these values: {exc.message}",
                            {"values": values}) from exc
        except BaseException:
            self._restore(before, state)
            raise

    def _restore(self, before: dict[str, Any], state: tuple[bool, dict[int, bool]]) -> None:
        dirty, fixed = state
        self._batch = True
        try:
            for key, value in before.items():
                self.set_param(key, value)
            for s in self.lens.surfaces:
                s.semi_fixed = fixed.get(s.index, s.semi_fixed)
        finally:
            self._batch = False
        self._changed()
        self._dirty = dirty

    def _evaluate_merit(self):
        from saos.backend import rtc_merit

        self._designing("the merit function")
        self._used.update(r.type for r in self.merit if r.type not in rtc_merit.INERT)
        return rtc_merit.Evaluator(self, self.merit).evaluate()

    def merit_wizard(self, settings: dict[str, Any]) -> int:
        """rtc 的序列优化向导（rtc_merit.wizard_rows）；start_at 之前的行保留，其后换成向导的行（同 OpticStudio）。"""
        from saos.backend import rtc_merit

        lens = self._designing("the optimisation wizard")
        start_at = settings.get("start_at", 1)
        if isinstance(start_at, bool) or not isinstance(start_at, int) or not 1 <= start_at <= len(self.merit) + 1:
            raise SaosError(ErrorCode.BAD_ARGS, f"optimization wizard start_at must be 1–{len(self.merit) + 1}, got {start_at!r}")
        rows = self.merit[:start_at - 1] + rtc_merit.wizard_rows(lens, settings, glasses=self.glasses)
        rtc_merit.Evaluator.execution_rows(self, rows)
        self.merit, self._dirty = rows, True
        return len(self.merit)

    def merit_add(self, rows: list[dict[str, Any]]) -> int:
        self.merit_append(rows)
        return len(self.merit)

    def merit_append(self, rows: list[dict[str, Any]]) -> list[int]:
        """同 ZosBackend.merit_append：插在第一个 DMFS 之前；rtc 算不了的操作数整批拒绝，评价函数不变。"""
        from saos.backend import rtc_merit
        from saos.ctx.rows import compile_rows

        self._designing("merit rows")
        position = next((k for k, r in enumerate(self.merit) if r.type == "DMFS"), len(self.merit))
        try:
            specs = compile_rows(rows, position + 1)
        except ValueError as exc:
            raise SaosError(ErrorCode.BAD_ARGS, f"merit rows: {exc}") from exc
        added = rtc_merit.from_specs(specs)
        merged = self.merit[:position] + added + self.merit[position:]
        rtc_merit.Evaluator.execution_rows(self, merged)
        self.merit, self._dirty = merged, True
        return list(range(position + 1, position + 1 + len(added)))

    def merit_clear(self) -> None:
        self._designing("the merit function")
        self.merit, self._dirty = [], True

    def merit_value(self) -> float:
        """OpticStudio 定义的评价函数值；有正权重的行算不出时为 inf。/ The merit value; inf when a weighted row fails."""
        return self._evaluate_merit().merit if self.merit else 0.0

    def merit_rows(self) -> list[dict[str, Any]]:
        if not self.merit:
            return []
        result = self._evaluate_merit()
        return [{"row": k + 1, "type": r.type, "target": r.target, "weight": r.weight,
                 "value": None if k in result.hidden else result.values[k],
                 "contribution": result.contributions[k], **({"error": result.failed[k]} if k in result.failed else {})}
                for k, r in enumerate(self.merit) if r.type != "BLNK"]

    def merit_jacobian(self, *, method: str = "hybrid") -> dict[str, Any]:
        """当前镜头处评价函数对各变量的雅可比，局部优化每一步用的就是它（切向与逐行差分回退，可用 difference 强制前向差分）。
        residuals[i] = √权重·(值 − 目标)，对应 rows[i] 行；jacobian[i][j] = ∂residuals[i]/∂variables[j]。边界类行不进残差，
        在 constraints 里：values ≥ 0 为满足，jacobian 同样按变量排列。镜头算完后回到原值。
        The Jacobian of the merit function at the current lens, the one each local-optimisation step uses. method="difference" requests forward differences.
        differenced_rows lists the one-based fallback rows. residuals[i] = sqrt(weight)·(value − target) of merit row rows[i];
        jacobian[i][j] = d residuals[i] / d variables[j]. Boundary rows are constraints (values >= 0 when met) with their
        own Jacobian. variable_effects gives the change of every raw row value and the merit per unit variable.
        Singular values use the unscaled residual Jacobian; condition_number is null for a deficient column rank.
        The lens is back at its values afterwards."""
        from saos.backend import rtc_optim

        if method not in ("hybrid", "difference"):
            raise SaosError(ErrorCode.BAD_ARGS, "Jacobian method must be hybrid or difference")
        problem = self._problem()
        dirty = self._dirty
        base = problem.measure(problem.values())
        if base is None:
            raise SaosError(ErrorCode.BAD_ARGS, "the merit function cannot be computed at the current lens (a row has no value, e.g. a ray "
                            "misses or is totally internally reflected)", {"rows_failed": rtc_optim._failed_rows(problem)})
        effects = {}
        try:
            jacobian, constraints = problem.jacobian(base, effects=effects, method=method)
        finally:
            self._dirty = dirty
        return {"variables": list(problem.keys), "steps": [float(v) for v in problem.steps], "rows": problem.targets(),
                "differenced_rows": problem.differenced_rows, "variable_effects": effects, **rtc_optim.spectrum(jacobian),
                "residuals": [float(v) for v in base.r], "jacobian": jacobian.tolist(), "merit": float(base.merit),
                "constraints": {"labels": list(base.labels), "values": [float(v) for v in base.g], "jacobian": constraints.tolist()},
                "evaluations": problem.evaluations, "backend": "rtc"}

    def _problem(self):
        from saos.backend import rtc_merit, rtc_optim

        keys = self.variables()
        if not keys:
            raise SaosError(ErrorCode.BAD_ARGS, "the lens has no variables; make some with saos opt vary first")
        if not any(r.weight > 0 and r.type not in rtc_merit.INERT for r in self.merit):
            raise SaosError(ErrorCode.BAD_ARGS, "the merit function has no row with a positive weight; build it with saos opt merit")
        self._used.update(r.type for r in self.merit if r.type not in rtc_merit.INERT)
        return rtc_optim.Problem(self, self.merit, keys)

    def optimize(self, cycles: str, cores: int | None = None, *, max_seconds: float | None = None,
                 on_progress=None, should_cancel=None, algorithm: str | None = None) -> dict[str, Any]:
        """默认用带精确约束的阻尼最小二乘，od 沿正交方向采样；cycles 换成迭代次数（auto 到收敛，至多 CYCLES["auto"] 次）。
        结果字段同 ZosBackend.optimize，另有约束数、违背量和是否收敛。cores 不用（单线程）。
        Damped least squares with exact constraints or derivative-free orthogonal sampling (od). Cycles count iterations. Result fields as ZosBackend.optimize plus
        constraint counts, violation and convergence. constraint_diagnostics gives tight bounds and endpoint multipliers
        for half the squared weighted residual norm, plus the norm of its stationarity residual. cores is unused (single thread)."""
        import time

        from saos.backend import rtc_optim

        self._designing("local optimisation")
        if cycles not in CYCLES:
            raise SaosError(ErrorCode.BAD_ARGS, f"cycles must be one of {list(CYCLES)}")
        if algorithm not in (None, "auto", "dls", "od"):
            raise SaosError(ErrorCode.BAD_ARGS, f"algorithm must be auto, dls or od, got {algorithm!r}")
        problem = self._problem()
        deadline = time.monotonic() + float(max_seconds) if max_seconds is not None else None
        solver = rtc_optim.orthogonal_sampling if algorithm == "od" else rtc_optim.local
        run = solver(problem, iterations=CYCLES[cycles], deadline=deadline, should_cancel=should_cancel, on_progress=on_progress, diagnostics=True)
        return {**rtc_optim.summary(run, problem), "backend": "rtc"}

    def optimize_search(self, kind: str, cores: int | None = None, *, max_seconds: float,
                        on_progress=None, should_cancel=None, rel: float | None = None) -> dict[str, Any]:
        """Hammer、多启动或逃逸函数搜索（rtc_optim.search），到 max_seconds 或取消为止；结束后镜头是找到的最好解。找到的系统写在镜头文件旁
        （多启动和逃逸搜索 GLOPT_NNNN.zmx 按评价函数从小到大，Hammer 为 <镜头>_0000_HAMMER.zmx），由后台进程归档，同 OpticStudio。
        Hammer, multi-start or escape-function search until max_seconds or a cancel; the lens ends on the best solution. The systems found are
        written next to the lens file for the daemon to archive, as OpticStudio does."""
        from saos.backend import rtc_optim
        from saos.budget import outcome

        lens = self._designing("optimisation search")
        problem = self._problem()
        before = [self._material_text(s) for s in lens.surfaces]
        result = rtc_optim.search(problem, kind, max_seconds=max_seconds, substitutes=self._substitutes(),
                                  should_cancel=should_cancel, on_progress=on_progress, rel=rel, workers=max(1, int(cores or 1)))
        self._write_search(kind, result, problem)
        final = self.merit_value()
        initial = result["initial_merit"]
        improved = outcome(initial, final, converged=False, stopped_by=result["stopped_by"])["improved"]
        found = math.isfinite(result["best"].merit)
        out = {"initial_merit": initial, "final_merit": final, "systems": result["systems"], "variables": len(problem.keys),
               "targets": sum(1 for r in self.merit if r.weight > 0 and r.type not in ("BLNK", "DMFS")),
               "succeeded": improved and found and result["stopped_by"] is None, "solver_succeeded": found, "improved": improved,
               "converged": None, "stopped_by": result["stopped_by"], "elapsed_s": result["elapsed_s"], "seed": result["seed"],
               "best_at_s": result["best_at_s"], "checkpoints": result["checkpoints"], "workers": result["workers"],
               "substitutes": {str(s): len(names) for s, names in self._substitutes().items()}, "backend": "rtc"}
        if not found:
            out["note"] = "no solution met every constraint; the lens is back at its start"
        if kind in ("global", "escape"):
            out["best_merits"] = [c.merit for c in result["kept"]]
        out["materials_changed"] = [{"surface": i, "before": a, "after": b, "status": self.glass_status(b, list(lens.catalogs))}
                                    for i, (a, b) in enumerate(zip(before, (self._material_text(s) for s in lens.surfaces)))
                                    if a.upper() != b.upper()]
        return out

    def _write_search(self, kind: str, result: dict[str, Any], problem) -> None:
        """把搜索找到的系统写在镜头文件旁（没存过盘的镜头不写），最后回到最好解。"""
        if self.path is None:
            return
        best = result["best"]
        folder, stem = self.path.parent, self.path.stem
        chosen = result["kept"] if kind in ("global", "escape") else ([best] if math.isfinite(best.merit) else [])
        try:
            for k, candidate in enumerate(chosen):
                for s, name in candidate.glasses.items():
                    self.set_param(f"{s}.material", name)
                problem.apply(candidate.x)
                self._write(folder / (f"GLOPT_{k:04d}.zmx" if kind in ("global", "escape") else f"{stem}_{k:04d}_HAMMER.zmx"))
        finally:
            for s, name in best.glasses.items():
                self.set_param(f"{s}.material", name)
            problem.apply(best.x)

    # ---- 流程图窗口

    @staticmethod
    def _aperture_spec(surface) -> dict[str, Any]:
        """面孔径写成 ZOS 后端 _aperture_dict 的形式，交给 saos.geometry。"""
        code = surface.aperture_code
        common = {"ApertureXDecenter": surface.ap_dx, "ApertureYDecenter": surface.ap_dy}
        if code == 1:
            return {"type": "CircularAperture", "MinimumRadius": surface.ap_min, "MaximumRadius": surface.ap_max, **common}
        if code == 2:
            return {"type": "CircularObscuration", "MinimumRadius": surface.ap_min, "MaximumRadius": surface.ap_max, **common}
        if code == 4:
            return {"type": "RectangularAperture", "XHalfWidth": surface.ap_min, "YHalfWidth": surface.ap_max, **common}
        if code in (5, 6, 7):
            kind = {5: "RectangularObscuration", 6: "EllipticalAperture", 7: "EllipticalObscuration"}[code]
            return {"type": kind, "XHalfWidth": surface.ap_min, "YHalfWidth": surface.ap_max, **common}
        if code == 3:
            return {"type": "Spider", "NumberOfArms": int(surface.ap_max), "WidthOfArms": surface.ap_min, **common}
        return {"type": "FloatingAperture" if code == 10 else "None"}

    def _geometry_items(self) -> list[dict[str, Any]]:
        """交叠检查的面，取法同 ZosBackend._geometry_items：网格到零件外缘，净口径外面形照常延伸。"""
        from saos import geometry

        lens = self._need_lens()
        items = []
        for surface in lens.surfaces[1:-1]:
            item = {"index": surface.index, "type": TYPE_NAMES.get(surface.type, surface.type), "comment": surface.comment,
                    "material": self._material_text(surface), "sd": surface.semi_diameter}
            if surface.type != "COORDBRK" and surface.semi_diameter > 0:
                ap = geometry.aperture(self._aperture_spec(surface), surface.semi_diameter)
                rotation, origin = self.global_matrix(surface.index)
                item.update(clear=geometry.extent(ap), edge=max(surface.semi_diameter, surface.mech_semi_diameter), ap=ap,
                            rot=rotation.ravel().tolist(), off=origin.tolist())
            items.append(item)
        radii = geometry.part_radii(items)
        for item in items:
            if "clear" not in item:
                continue
            ap, clear = item["ap"], item["clear"]
            outer = radii.get(item["index"], clear)
            if not ap["explicit"] and outer > clear:
                ap = {**ap, "hx": outer, "hy": outer}
            grid = geometry.polar_points(geometry.extent(ap))
            sags = geometry.fill_beyond(grid, [self.sag(item["index"], x, y) for x, y in grid], clear)
            item.update(sd=geometry.extent(ap), ap=ap, sags=geometry.fill_outside(grid, sags, ap))
        return items

    def interference(self) -> dict[str, Any]:
        from saos import geometry

        count = self.configuration_count()
        if count < 2:
            return geometry.interference(self._geometry_items())
        current, results = self.config, []
        try:
            for c in range(1, count + 1):
                self.select_configuration(c)
                results.append(geometry.interference(self._geometry_items()))
        finally:
            self.select_configuration(current)
        return geometry.merge_configurations(results)

    def viz_data(self, folder: Path | None, *, fan: int = 7, full: bool = True, rays: bool = True) -> dict[str, Any]:
        """流程图窗口的数据，结构同 ZosBackend.viz_data：逐面几何、布局光线、Lens Data、交叠检查；full 时（每轮的 viz.json）
        另有点列图（spot）、光线扇图（fan）和 FFT MTF（mtf）。另带 backend 与 unverified，窗口据此标明数值来自 rtc。
        Data for the workflow window shaped like ZosBackend.viz_data; with full also the spot, ray fan and FFT MTF.
        backend and unverified tell the window the numbers come from rtc."""
        from rtc.trace import trace

        from saos import geometry

        lens = self._need_lens()
        info = self.system_info()
        image = len(lens.surfaces) - 1
        primary = lens.primary_wave
        system = self._system(primary)
        sx, sy = system._field_scale()
        norm = [((x / sx) if sx else 0.0, (y / sy) if sy else 0.0) for x, y, _ in lens.fields]
        poses = {s.index: system.global_matrix(s.index) for s in lens.surfaces[1:]}
        timings: dict[str, float] = {}
        errors: dict[str, str] = {}
        started = time.monotonic()
        surfaces = []
        for surface in lens.surfaces[1:]:
            i, sd = surface.index, surface.semi_diameter
            item = {"index": i, "type": surface.type, "comment": surface.comment, "material": self._material_text(surface),
                    "semi_diameter": sd, "is_stop": surface.is_stop}
            if surface.type != "COORDBRK" and sd > 0:
                rotation, off = poses[i]
                item["vertex"] = off.tolist()
                ap = geometry.aperture(self._aperture_spec(surface), sd)
                if ap["explicit"]:
                    item["aperture"] = {k: ap[k] for k in ("shape", "hx", "hy", "dx", "dy")}
                y_lo, y_hi, x_at = geometry.chord(ap, "y")
                x_lo, x_hi, y_at = geometry.chord(ap, "x")
                lines = {"profile_y": [(x_at, y_lo + (y_hi - y_lo) * k / 20) for k in range(21)],
                         "profile_x": [(x_lo + (x_hi - x_lo) * k / 20, y_at) for k in range(21)],
                         "rim": geometry.outline(ap, 32)}
                for key, points in lines.items():
                    sags = [self.sag(i, x, y) for x, y in points]
                    if any(v is None for v in sags):
                        errors.setdefault("sag", f"no sag on surface {i}; drawn flat")
                    item[key] = [(rotation @ [x, y, v or 0.0] + off).tolist() for (x, y), v in zip(points, sags)]
                masks = geometry.obscuration_paths(self._aperture_spec(surface), sd)
                if any(masks.values()):
                    item["obscuration"] = {key: [[(rotation @ [x, y, self.sag(i, x, y) or 0.0] + off).tolist() for x, y in line]
                                                   for line in paths] for key, paths in masks.items()}
            surfaces.append(item)
        timings["geometry"] = round(time.monotonic() - started, 3)
        started = time.monotonic()
        clash = geometry.interference(self._geometry_items())
        timings["interference"] = round(time.monotonic() - started, 3)
        started = time.monotonic()
        paths = []
        if rays:
            steps = [2 * k / (fan - 1) - 1 for k in range(fan)]
            layout = [(f, hx, hy, 0.0, p) for f, (hx, hy) in enumerate(norm) for p in steps] +                      [(f, hx, hy, p, 0.0) for f, (hx, hy) in enumerate(norm) for p in steps if p != 0.0]
            arr = np.asarray([r[1:] for r in layout], dtype=float)
            try:
                block = trace(system, arr[:, 2], arr[:, 3], arr[:, 0], arr[:, 1])
            except NotImplementedError as exc:
                errors["layout_rays"] = str(exc)
                block = None
            for r, (f, _, _, px, py) in enumerate(layout if block is not None else []):
                points, first = [], None
                for k, index in enumerate(block.surface_index):
                    error, vig = int(block.error[r]), int(block.vig[r])
                    if error and abs(error) <= index:
                        break
                    rotation, off = poses[index]
                    points.append((rotation @ [block.x[r, k], block.y[r, k], block.z[r, k]] + off).tolist())
                    if first is None:
                        first = (rotation @ [block.l[r, k], block.m[r, k], block.n[r, k]]).tolist()
                    if vig and vig <= index:
                        break
                if points:
                    paths.append({"field": f, "px": px, "py": py, "points": points, "start_dir": first})
        timings["layout_rays"] = round(time.monotonic() - started, 3)
        stop = next((s for s in surfaces if s["is_stop"]), None)
        out = {
            "backend": "rtc", "unverified": self.unverified(),
            "system": {**{k: info[k] for k in ("title", "lens_units", "aperture", "fields", "wavelengths", "stop_surface")},
                       "primary_wave": primary, "normalization": lens.field_normalization.capitalize(), "normalized_fields": norm,
                       "stop_semi_diameter": stop["semi_diameter"] if stop else None, "image_surface": image,
                       "non_axial": system.has_pose or any(s.type in rtc_lens.NON_ROTATIONAL_TYPES for s in lens.surfaces),
                       "backend": "rtc"},
            "surfaces": surfaces,
            "layout": {"wave": primary, "rays": paths, **({} if rays else {"rays_paused": True})},
            "lens_data": self.surfaces(),
            "interference": clash,
            "timings_s": timings, "errors": errors,
        }
        if not full:
            return out
        for key, make in (("spot", lambda: self._spot_plot(norm)), ("ray_fan", lambda: self._fan_plot(norm)), ("mtf", lambda: self._mtf_plot(errors))):
            started = time.monotonic()
            try:
                out[key] = make()
            except (SaosError, ValueError, NotImplementedError, FloatingPointError) as exc:
                errors[key if key != "mtf" else "FftMtf"] = getattr(exc, "message", None) or str(exc)
            timings[key] = round(time.monotonic() - started, 3)
        return out

    def _spot_plot(self, norm, pupil_grid: int = 31) -> dict[str, Any]:
        """点列图：方形网格取单位圆内的光瞳点，各视场各波长追到像面，相对主波长主光线（同 ZosBackend.viz_data）；
        RMS、GEO 为全部波长按权重合在一起、相对同一主光线的值（µm），每个波长一列同值，形式同 OpticStudio 的 Standard Spot。
        The spot diagram as ZosBackend.viz_data draws it; RMS and GEO over every wavelength by weight about the primary
        chief ray (µm), one equal value per wavelength column as OpticStudio's Standard Spot gives."""
        from rtc.trace import trace

        lens = self.lens
        if lens.afocal_unit:
            raise NotImplementedError("the layout spot plot uses length axes; angular results are available from standard_spot")
        grid = np.array([2 * k / (pupil_grid - 1) - 1 for k in range(pupil_grid)])
        px, py = np.meshgrid(grid, grid)
        inside = px * px + py * py <= 1.0
        pupil = np.column_stack((px[inside], py[inside]))
        waves = lens.active_wavelengths
        fields, rms, geo = [], [], []
        for f, (hx, hy) in enumerate(norm):
            chief = trace(self._system(lens.primary_wave), [0.0], [0.0], hx, hy)
            ok_chief = int(chief.error[0]) == 0 and int(chief.vig[0]) == 0
            cx, cy = (float(chief.x[0, -1]), float(chief.y[0, -1])) if ok_chief else (0.0, 0.0)
            per_wave, r2, wt, far = [], 0.0, 0.0, 0.0
            for w, (_, weight) in enumerate(waves, 1):
                system = self._system(w)
                block = trace(system, *system.equal_flux_pupil(pupil).T, hx, hy)
                ok = (block.error == 0) & (block.vig == 0)
                dx, dy = block.x[ok, -1] - cx, block.y[ok, -1] - cy
                per_wave.append([[round(float(a), 7), round(float(b), 7)] for a, b in zip(dx, dy)])
                if ok.any():
                    r2 += float(weight) * float(np.mean(dx * dx + dy * dy))
                    wt += float(weight)
                    far = max(far, float(np.max(np.hypot(dx, dy))))
            fields.append({"field": f, "chief": [cx, cy] if ok_chief else None, "points": per_wave})
            value = 1000.0 * math.sqrt(r2 / wt) if wt > 0 and ok_chief else None
            rms.append([value] * len(waves))
            geo.append([1000.0 * far if ok_chief else None] * len(waves))
        return {"reference": "chief ray, primary wavelength", "pupil_grid": pupil_grid, "fields": fields, "rms_radius": rms,
                "geo_radius": geo, "analysis_settings": {"ReferTo": "ChiefRay", "Pattern": "square grid", "RayDensity": pupil_grid}}

    def _fan_plot(self, norm, points: int = 21) -> dict[str, Any]:
        """光线扇图：子午扇（Px = 0）的 ey 与弧矢扇（Py = 0）的 ex，相对主波长主光线，各波长一条，单位同镜头；
        追不到像面的点为 None。/ Ray fans about the primary chief ray: ey along Py and ex along Px, one curve per wavelength."""
        from rtc.trace import trace

        lens = self.lens
        if lens.afocal_unit:
            raise NotImplementedError("the layout fan plot uses length axes; angular results are available from ray_fans")
        pupil = [2 * k / (points - 1) - 1 for k in range(points)]
        zero = np.zeros(points)
        p = np.array(pupil)
        fields = []
        for f, (hx, hy) in enumerate(norm):
            chief = trace(self._system(lens.primary_wave), [0.0], [0.0], hx, hy)
            if int(chief.error[0]) or int(chief.vig[0]):
                fields.append({"field": f, "tangential": None, "sagittal": None})
                continue
            cx, cy = float(chief.x[0, -1]), float(chief.y[0, -1])
            tangential, sagittal = [], []
            for w in range(1, len(lens.active_wavelengths) + 1):
                system = self._system(w)
                t_block, s_block = trace(system, zero, p, hx, hy), trace(system, p, zero, hx, hy)
                t_ok = (t_block.error == 0) & (t_block.vig == 0)
                s_ok = (s_block.error == 0) & (s_block.vig == 0)
                tangential.append([float(v - cy) if k else None for v, k in zip(t_block.y[:, -1], t_ok)])
                sagittal.append([float(v - cx) if k else None for v, k in zip(s_block.x[:, -1], s_ok)])
            fields.append({"field": f, "tangential": tangential, "sagittal": sagittal})
        return {"pupil": pupil, "reference": "chief ray, primary wavelength", "fields": fields}

    def _mtf_plot(self, errors: dict[str, str]) -> dict[str, Any]:
        series, problems = self._mtf_series(list(range(1, len(self.lens.fields) + 1)), None, 64, 0.0, True)
        if problems:
            errors["FftMtf"] = "; ".join(f"{p['part']}: {p['message']}" for p in problems)
        if not any(s["description"] != "Diff. Limit" for s in series):
            raise ValueError(errors.get("FftMtf") or "no field gave an MTF")
        return {"series": series, "spot": None, "settings": {"SampleSize": "S_64x64", "Type": "Modulation", "ShowDiffractionLimit": True,
                                                              "backend": "rtc"}}

    def configuration_count(self) -> int:
        return max(1, self.lens.num_configs)

    def current_configuration(self) -> int:
        return self.config

    def select_configuration(self, n: int) -> None:
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= self.configuration_count():
            raise SaosError(ErrorCode.BAD_ARGS, f"configuration must be 1–{self.configuration_count()}, got {n!r}")
        if n != self.config:
            self.config = n
            self._changed(edit=False)

    # ---- 参数

    def _index(self, ref: Any) -> int:
        from saos.lensdata import surface

        return surface(self, ref)

    @staticmethod
    def _grid_node(surface, n):
        grid = surface.grid
        if grid is None or not 0 <= n < grid.nx * grid.ny:
            raise SaosError(ErrorCode.BAD_ARGS, f"surface {surface.index} has no grid node {n}")
        return grid.nodes[n // grid.nx, n % grid.nx]

    def get_param(self, key: str) -> Any:
        from saos.lensdata import GRID_RE, PAR_RE, parse_key

        kind, ref, param = parse_key(key, grid_nodes=True)
        lens = self.lens
        if kind == "system":
            if ref == "aperture":
                return _aperture_value(lens)
            if ref == "wave":
                return lens.active_wavelengths[self._slot(param, len(lens.active_wavelengths), "wave")][0]
            if ref in ("field_x", "field_y"):
                row = lens.fields[self._slot(param, len(lens.fields), "field")]
                return rtc_lens.field_row(lens.field_type, *row)[0 if ref == "field_x" else 1]
            if ref == "config":
                cell = self._config_cell(param)
                if cell.op == "THIC":
                    return lens.thickness(cell.surface, cell.config)
                if not lens.plain_configurations and cell.solve_code not in (0, 1):
                    from rtc import thermal

                    thermal.refresh(lens)
                return cell.text if cell.op == "GLSS" else cell.value
            raise _unsupported(f"rtc cannot read {key}")
        if kind != "surface":
            raise _unsupported(f"rtc cannot read {key}")
        s = lens.surface(self._index(ref))
        if param == "radius":
            return self._radius(s)
        if param == "curvature":
            return s.curvature
        if param == "thickness":
            return lens.thickness(s.index, self.config)
        if param == "conic":
            return self._conic(s)
        if param in ("semi_diameter", "mech_semi_diameter", "comment"):
            return getattr(s, param)
        if param == "material":
            return self._material(s)
        if param in ("nd", "vd", "dpgf"):
            from rtc.material import as_model

            spec = _material_call(as_model, s.material, self._catalog(), lens.catalogs)
            return getattr(spec, param)
        if grid := GRID_RE.fullmatch(param):
            return float(self._grid_node(s, int(grid[1]))[0])
        m = PAR_RE.match(param)
        if m:
            return float(s.params.get(int(m.group(1)), 0.0))
        raise _unsupported(f"rtc cannot read {param}")

    def set_param(self, key: str, value: Any) -> None:
        if getattr(self, "_batch", False) or not self.lens or not any(s.solves for s in self.lens.surfaces):
            self._set_param(key, value)
            return
        saved = copy.deepcopy(self.lens), dict(self.held), self._dirty, set(self.unverified_paths)
        try:
            self._set_param(key, value)
        except BaseException:
            self.lens, self.held, self._dirty, self.unverified_paths = saved
            self._systems.clear()
            self._view = None
            raise

    def _set_param(self, key: str, value: Any) -> None:
        from saos.lensdata import GRID_RE, PAR_RE, parse_key

        kind, ref, param = parse_key(key, grid_nodes=True)
        lens = self.lens
        if kind == "system":
            self._guard(key)
            number = parse_numeric(key, value)
            if ref == "aperture":
                if lens.aperture_type == "FLOA":
                    raise _unsupported("float by stop size has no aperture value; the stop surface's semi_diameter sets the aperture")
                if not 0 < number < {"CONE": 90, "OBNA": 1}.get(lens.aperture_type, math.inf):
                    raise _unsupported("invalid value for this system aperture")
                lens.aperture_value = number
            elif ref == "wave":
                k = self._slot(param, len(lens.active_wavelengths), "wave")
                self._validate_wavelength(number)
                lens.wavelengths[k] = (number, lens.wavelengths[k][1])
            elif ref in ("field_x", "field_y"):
                k = self._slot(param, len(lens.fields), "field")
                x, y, w = rtc_lens.field_row(lens.field_type, *lens.fields[k])
                lens.fields[k] = rtc_lens.field_row(lens.field_type, number if ref == "field_x" else x, number if ref == "field_y" else y, w, native=True)
            elif ref == "config":
                cell = self._config_cell(param)
                if cell.solve_code not in (0, 1):
                    raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"{key} follows configuration {cell.source_config}; make it fixed first")
                if cell.op == "GLSS":
                    raise _unsupported(f"rtc cannot write {key}: set the material of the surface in its configuration")
                cell.value, cell.edited = number, True
            else:
                raise _unsupported(f"rtc cannot write {key}")
            self._changed()
            return
        if kind != "surface":
            raise _unsupported(f"rtc cannot write {key}")
        index = self._index(ref)
        s = lens.surface(index)
        name = "radius" if param == "curvature" else param
        if param in ("nd", "vd", "dpgf") and f"{index}.material" in self.held:
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"surface {index} material is held by a solve")
        if f"{index}.{name}" in self.held:
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"surface {index} {name} is held by a {self.held[f'{index}.{name}']} solve")
        if param == "comment":
            s.comment = "" if value is None else str(value)
            return
        self._guard(key)
        cell = self._surface_cell(index, param)
        if cell is not None and cell.solve_code not in (0, 1):
            raise SaosError(ErrorCode.VALUE_NOT_APPLIED, f"surface {index} {param} follows configuration {cell.source_config} in configuration {self.config}; "
                            "change it there")
        if PAR_RE.match(param) and cell is None and not lens.plain_configurations and any(r.op == "PRAM" and r.surface == index for r in lens.mce):
            raise _unsupported(f"surface {index} {param}: multi-configuration rows hold Par 1–8 only, so this term would not follow the temperature")
        if param == "material":
            self._set_material(s, value)
        elif param in ("nd", "vd", "dpgf"):
            from rtc.material import as_model

            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise SaosError(ErrorCode.BAD_ARGS, f"{key} needs a finite number")
            spec = _material_call(as_model, s.material, self._catalog(), lens.catalogs)
            self._set_material(s, _material_call(replace, spec, **{param: float(value)}))
        elif param in ("radius", "curvature"):
            number = parse_numeric(param, value)
            curvature = (0.0 if math.isinf(number) or number == 0 else 1.0 / number) if param == "radius" else number
            if curvature != s.curvature and rtc_lens.lacks_column(s.type, "radius"):
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {index} ({TYPE_NAMES.get(s.type, s.type)}) has no radius")
            if index == 1 and curvature and lens.direct_stop_aim:
                new_mode = lens.field_type in ("OP2", "OP4") or lens.aperture_type == "WFNO"
                copy_requires_plane = not self.standalone and (math.isfinite(lens.surface(0).thickness) or lens.ray_aiming == 1)
                if new_mode or copy_requires_plane:
                    raise _unsupported("this aiming combination requires the first stop to remain planar")
            s.curvature = curvature
        elif param == "thickness":
            number = parse_numeric(param, value)
            if index == 0:
                if not math.isfinite(number) and (lens.aperture_type in ("OBNA", "CONE") or lens.field_type == "OP1"):
                    raise _unsupported("object heights and object NA require a finite object distance")
                if math.isfinite(number) and (lens.aperture_type == "FNO" or
                        (not self.standalone and not lens.direct_stop_aim and (lens.ray_aiming or any(s.has_pose for s in lens.surfaces)))):
                    raise _unsupported("finite distance is not supported with these system settings")
            s.thickness = number
        elif param == "conic" and rtc_lens.lacks_column(s.type, "conic"):
            # 读出的值（无圆锥面型为 inf，坐标断点为 0）原样写回（kept 恢复时）不改任何东西；其他值无处可写
            if parse_numeric(param, value) != self._conic(s):
                raise SaosError(ErrorCode.BAD_ARGS, f"surface {index} ({TYPE_NAMES.get(s.type, s.type)}) has no conic")
        elif param in ("conic", "semi_diameter", "mech_semi_diameter"):
            number = parse_numeric(param, value)
            check_size(param, number)
            if param == "semi_diameter" and lens.aperture_type == "FLOA" and s.is_stop and number <= 0:
                raise SaosError(ErrorCode.BAD_ARGS, "Float By Stop Size 的光阑半口径必须大于零")
            setattr(s, param, number)
            if param == "semi_diameter":
                s.semi_fixed = True
                if s.aperture_code == 10:
                    s.ap_max = number
        elif grid := GRID_RE.fullmatch(param):
            row = self._grid_node(s, int(grid[1]))
            number = parse_numeric(param, value)
            if not math.isfinite(number):
                raise SaosError(ErrorCode.BAD_ARGS, "grid node values must be finite")
            row[0] = number
        elif PAR_RE.match(param):
            n = int(PAR_RE.match(param).group(1))
            number = parse_numeric(param, value)
            if s.type in rtc_lens.SURFACE_TYPES:
                if getattr(self, "_batch", False):
                    self._edited_shapes.add(index)
                else:
                    self._validate_shape(replace(s, params={**s.params, n: number}))
            s.params[n] = number
            if n > 12:
                s.extra[n - 12] = s.params[n]
        else:
            raise _unsupported(f"rtc cannot write {param}")
        self._write_cell(index, param)
        self._changed()

    @staticmethod
    def _validate_shape(surface) -> None:
        from rtc import geometry

        try:
            geometry.make(surface).row()
        except (ValueError, NotImplementedError) as exc:
            raise _unsupported(f"surface {surface.index} type {surface.type}: {exc}") from exc

    def _write_cell(self, index: int, param: str) -> None:
        """改了 LDE 的值：有这一行时同步写进当前结构的单元格（set_param 已挡住拾取和热跟随的格）。"""
        s = self.lens.surface(index)
        cell = self._surface_cell(index, param)
        if cell is None:
            return
        if cell.op == "GLSS":
            cell.text, cell.edited = s.glass, True
            return
        from saos.lensdata import PAR_RE

        match = PAR_RE.match(param)
        value = s.params[int(match.group(1))] if match else s.curvature if param in ("radius", "curvature") else getattr(s, param)
        cell.value, cell.edited = float(value), True

    def _guard(self, key: str) -> None:
        if self.held and not self.standalone and not self.freeze_solves:
            supported = {f"{s.index}.{col}": v.kind for s in self.lens.surfaces for col, v in s.solves.items()
                         if lde_solves.recompute_issue(self.lens, s.index, v) is None}
            frozen = {k: kind for k, kind in self.held.items() if supported.get(k) != kind}
            if frozen:
                raise _unsupported(f"cannot change {key}: the lens has solves rtc does not recompute ({frozen}); "
                                   "pass freeze_solves=True to keep their saved values fixed in rtc, or make them fixed")

    def _set_material(self, s, value: Any) -> None:
        from rtc.material import Catalog, Mirror, material_spec, resolve

        spec = _material_call(material_spec, value)
        if s.index == 0 and spec is not None:
            raise _unsupported("rtc assumes air in object space")
        if not isinstance(spec, Catalog) and any(r.op == "GLSS" and r.surface == s.index for r in self.lens.mce):
            raise _unsupported(f"surface {s.index} has GLSS rows; they hold catalog glasses only")
        # 增删反射面会翻转后面所有面的符号和厚度，属于换结构，rtc 只接受建模时就有的反射面
        if isinstance(spec, Mirror) or s.mirror:
            raise _unsupported(f"surface {s.index}: rtc cannot add or remove a mirror on a built lens; rebuild the lens")
        if s.type in grin.KINDS:
            candidate = copy.copy(s)
            candidate.material = spec
            for wavelength, _ in self.lens.active_wavelengths:
                self._grin_index(candidate, wavelength)
            s.material = spec
            return
        medium = _material_call(resolve, spec, self._catalog(), self.lens.catalogs)
        # 先查准入、算全部有效波长再提交，失败时材料和系统缓存都不变
        for wavelength, _ in self.lens.active_wavelengths:
            self._admit(medium, spec, wavelength)
            _material_call(medium.index, wavelength, self.lens.environment)
        s.material = spec

    def _validate_wavelength(self, wavelength: float) -> None:
        from rtc.material import resolve

        for s in self.lens.surfaces[1:]:
            if s.type in grin.KINDS:
                self._grin_index(s, wavelength)
                continue
            medium = _material_call(resolve, s.material, self._catalog(), self.lens.catalogs)
            self._admit(medium, s.material, wavelength)
            _material_call(medium.index, wavelength, self.lens.environment)

    @staticmethod
    def _slot(param: str, count: int, label: str) -> int:
        k = int(param)
        if not 1 <= k <= count:
            raise SaosError(ErrorCode.BAD_ARGS, f"{label} {k} out of range 1–{count}")
        return k - 1

    # ---- 追迹

    def trace_batch(self, rays, to: int):
        from rtc.trace import trace

        from saos.lensdata import Rays

        arr = np.asarray(list(rays) if not isinstance(rays, np.ndarray) else rays, dtype=float).reshape(-1, 5)
        if not 1 <= to < len(self.lens.surfaces):
            raise SaosError(ErrorCode.BAD_ARGS, f"rtc traces to surfaces 1–{len(self.lens.surfaces) - 1}, got {to}")
        out = np.zeros((len(arr), 9))
        waves = arr[:, 0].astype(int)
        count = len(self.lens.active_wavelengths)
        for w in np.unique(waves):
            if not 1 <= w <= count:
                raise SaosError(ErrorCode.BAD_ARGS, f"wavelength {w} out of range 1–{count}")
            sel = waves == w
            system = self._system(int(w))
            try:
                block = trace(system, arr[sel, 3], arr[sel, 4], arr[sel, 1], arr[sel, 2])
            except NotImplementedError as exc:
                raise _unsupported(f"rtc: {exc}") from exc
            k = block.surface_index.index(to)
            # 只有目标面及其之前的错误和渐晕才算数，与 OpticStudio 追到目标面为止一致
            error = np.where((np.abs(block.error) > 0) & (np.abs(block.error) <= to), block.error, 0)
            vig = np.where((block.vig > 0) & (block.vig <= to), block.vig, 0)
            target = np.full(len(error), k)
            reported_intercept = np.zeros(len(error), dtype=bool)
            alternate_path = False
            for j, item in enumerate(system.items):
                if alternate_path and j <= k:
                    stopped = (block.error == item.index) & np.isfinite(block.x[:, j])
                    target[stopped] = j
                    reported_intercept |= stopped
                if item.type in ("ALTERNAT", "ALTERNAO"):
                    alternate_path = True
                if item.type == "CHEBYSHV":
                    rx, ry = (item.surface.params.get(col, 1.) for col in (3, 4))
                    outside = (block.error == 2) & ((np.abs(block.x[:, j]) > rx) | (np.abs(block.y[:, j]) > ry))
                    error[outside] = 2 if j <= k else 0
                    if j <= k:
                        target[outside] = j
                        reported_intercept |= outside
            samples = np.arange(len(error))
            columns = [getattr(block, col)[samples, target] for col in ("x", "y", "z", "l", "m", "n")]
            rows = np.column_stack([error, vig, *columns, np.where(error == 0, system.pupil_weight(arr[sel, 3], arr[sel, 4]), 0.)])
            rows[(error != 0) & ~reported_intercept, 2:8] = np.nan
            out[sel] = rows
        return Rays.from_rows(arr, out, to)
