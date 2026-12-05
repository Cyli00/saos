"""读取 OpticStudio 顺序 .zmx。未识别的记录保存在 Surface.raw 或 Lens.raw 中。

Lens.import_surface_dat 与 Lens.export_surface_dat 处理网格和扩展样条的外部文件。
.zmx 的写出入口是 saos.backend.rtc_lens.write。XDAT 第 i 项对应面参数 12+i，
网格数据由 GDAT 和 GARR 记录保存。字段约定和真值来源见 rtc.geometry。
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field, replace
from math import isfinite, pi
from pathlib import Path
from typing import Any, Callable

from .grid_data import GridData, dat_output, dat_path
from .tolerance.rows import Row as ToleranceRow
from .solves import Solve, read_record
from .textio import decode_text
from .material.types import Catalog, CatalogOffset, Environment, MaterialSpec, MaterialUnsupported, Mirror, Model


# ---------------------------------------------------------------- 解码


def decode_zmx_bytes(data: bytes) -> str:
    """ZOS 保存的 .zmx 是 UTF-16LE + BOM；兼容 UTF-8 与纯 ASCII 变体。"""
    return decode_text(data)


# ---------------------------------------------------------------- 数据模型


AFOCAL_CODES = {"RR": "radians", "MR": "milliradians", "UR": "microradians", "DG": "degrees", "AM": "arcminutes", "AS": "arcseconds"}
RADIANS_PER_UNIT = {"radians": 1., "milliradians": .001, "microradians": 1e-6, "degrees": pi/180, "arcminutes": pi/10800, "arcseconds": pi/648000}

TILT_FIELDS = ("decenter_x", "decenter_y", "tilt_x", "tilt_y", "tilt_z")


@dataclass(frozen=True)
class TiltDecenter:
    """局部面坐标变换，平移单位为镜头单位，倾角单位为度。"""

    decenter_x: float = 0.0
    decenter_y: float = 0.0
    tilt_x: float = 0.0
    tilt_y: float = 0.0
    tilt_z: float = 0.0
    order: int = 0

    def __post_init__(self):
        if self.order not in (0, 1) or not all(isfinite(v.real) and isfinite(v.imag) for v in self.values()):
            raise ValueError("tilt/decenter needs finite offsets and angles, and order 0 or 1")

    def values(self):
        return (self.decenter_x, self.decenter_y, self.tilt_x, self.tilt_y, self.tilt_z)

    def reverse(self):
        return TiltDecenter(*(-v for v in self.values()), int(not self.order))


@dataclass
class Surface:
    index: int
    type: str = "STANDARD"
    curvature: float = 0.0          # 1/mm，等于 LDE "半径" 的倒数
    conic: float = 0.0              # LDE "圆锥系数" 列
    thickness: float = 0.0
    glass: str = ""                 # 目录玻璃名；模型玻璃为 ""（见 model_nd/model_vd）
    model_nd: float | None = None   # ___BLANK 时 nd
    model_vd: float | None = None   # ___BLANK 时 Vd
    comment: str = ""
    semi_diameter: float = 0.0       # DIAM（通光半口径）
    mech_semi_diameter: float = 0.0  # MEMA（机械半口径）
    #: DIAM / MEMA 第 2 列：1 为用户固定，0 为 OpticStudio 自动计算（存盘值是保存时算出的）
    semi_fixed: bool = False
    #: rtc 内存变量；原生文件只保存半口径数值，未猜写无存盘样本的变量求解。
    semi_variable: bool = False
    mech_fixed: bool = False
    is_stop: bool = False
    # ---- 面孔径（"Surface Properties > Aperture"）----
    #: 孔径类型码，按手册 §14.46 的表：
    #: 0 无 / 1 圆孔 / 2 圆遮挡 / 3 蜘蛛 / 4 矩形孔 / 5 矩形遮挡 /
    #: 6 椭圆孔 / 7 椭圆遮挡 / 8 用户孔 / 9 用户遮挡 / 10 浮动孔径。
    aperture_code: int = 0
    #: 第一个半口径槽位（按孔径类型复用）：
    #: 圆孔=最小半径、蜘蛛=臂宽、矩形/椭圆= x 半宽、浮动孔径= 半口径下限。
    ap_min: float = 0.0
    #: 第二个半口径槽位：圆孔=最大半径、蜘蛛=臂数、矩形/椭圆= y 半宽。
    ap_max: float = 0.0
    #: 孔径中心偏移。
    ap_dx: float = 0.0
    ap_dy: float = 0.0
    params: dict[int, float] = field(default_factory=dict)       # PARM n
    extra: dict[int, float] = field(default_factory=dict)        # XDAT n（= 参数 12+n）
    variable_params: set[int] = field(default_factory=set)       # VPAR
    #: ``CURV`` 行的第 2 列（半径列的求解类型）：0 固定 / 1 变量（30 个轮次里只有这两种）
    solve_radius: int = 0
    #: ``DISZ`` 行的第 2 列（厚度列的求解类型）：0 固定 / 1 变量。
    #: 30 个轮次里的 DISZ 全部只有一列，所以这条路径没有样本；按 LDE 的通用写法解析。
    solve_thickness: int = 0
    #: ``GLAS MIRROR``：反射面（材料列写 mirror）。
    mirror: bool = False
    raw: dict[str, str] = field(default_factory=dict)
    model_dpgf: float = 0.0
    solves: dict[str, Solve] = field(default_factory=dict)

    before: TiltDecenter | None = None
    after: TiltDecenter | None = None
    reverse_after: bool = False
    coating: str = ""
    coating_layers: dict[int, tuple[float, float, float]] = field(default_factory=dict)
    coating_pickups: bool = False
    grid: GridData | None = None
    component_records: list[str] = field(default_factory=list)
    grid_records: list[str] = field(default_factory=list)
    local_environment: Environment | None = None
    variable_grid: set[int] = field(default_factory=set)

    glass_offset: CatalogOffset | None = None

    @property
    def has_pose(self) -> bool:
        return self.before is not None or self.after is not None or self.type == "COORDBRK" or self.reverse_after

    @property
    def tce(self) -> float:
        """``TCED`` 行：这一面的膨胀系数（1e-6/K），文件里没有时为 0。"""
        fields = self.raw.get("TCED", "").split()
        return float(fields[1]) if len(fields) > 1 else 0.0

    @property
    def radius(self) -> float:
        return float("inf") if self.curvature == 0.0 else 1.0 / self.curvature

    @property
    def material(self) -> MaterialSpec:
        # 旧构造参数继续可用；统一视图不另存一份可失同步的材料状态。
        if self.mirror:
            return Mirror()
        if self.model_nd is not None:
            if self.model_vd is None:
                raise MaterialUnsupported(f"面 {self.index}: 模型玻璃缺少 Vd")
            return Model(self.model_nd, self.model_vd, self.model_dpgf)
        if self.glass_offset is not None and self.glass_offset.name == self.glass:
            return self.glass_offset
        return Catalog(self.glass) if self.glass else None

    @material.setter
    def material(self, spec: MaterialSpec):
        self.glass_offset = spec if isinstance(spec, CatalogOffset) else None
        if isinstance(spec, Mirror):
            self.glass, self.model_nd, self.model_vd, self.model_dpgf = "", None, None, 0.0
            self.mirror = True
        elif isinstance(spec, Model):
            self.glass, self.model_nd, self.model_vd, self.model_dpgf = "", spec.nd, spec.vd, spec.dpgf
            self.mirror = False
        elif isinstance(spec, Catalog) or spec is None:
            self.glass = spec.name if spec else ""
            self.model_nd, self.model_vd, self.model_dpgf = None, None, 0.0
            self.mirror = False
        else:
            raise MaterialUnsupported(f"面 {self.index}: 材料描述类型无效")


@dataclass
class MCEOperand:
    op: str
    surface: int
    config: int
    value: float
    #: 值单元格之后的求解数据列（原样保留，列语义只部分标定）。三件最终镜头的 THIC 都没有求解；
    #: 中间轮次出现过 pickup（scale −1 / offset 0.1），见 rtc.geometry 模块说明「其它实测事实」。
    solve: list[float] = field(default_factory=list)
    raw: str = ""
    #: GLSS 行的玻璃名（去掉引号）；其余行为空
    text: str = ""
    #: 读入后改过：存盘时按 :attr:`value` 重新生成这一行，而不是原样写回 :attr:`raw`
    edited: bool = False

    @property
    def solve_code(self) -> int:
        """求解码：0 固定、1 变量、2 结构拾取；热跟随的码随结构数变（见 :attr:`Lens.thermal_code`）。"""
        code = int(self.solve[0]) if self.solve and isfinite(self.solve[0]) else 0
        return 2 if code > 2 and len(self.solve) > 3 and code == 1 + self.solve[3] else code

    @property
    def param(self) -> int:
        """第二个整数参数（PRAM 的 Par 号）；其余行为 0。"""
        return int(self.solve[1]) if self.op == "PRAM" and len(self.solve) > 1 else 0

    @property
    def source_config(self) -> int:
        """拾取类求解的源结构。"""
        return int(self.solve[3]) if len(self.solve) > 3 else 1

    @property
    def pickup(self) -> tuple[float, float] | None:
        """厚度单元格受结构拾取控制时的比例和偏移。"""
        return self.pickup_terms if self.op == "THIC" and self.solve_code == 2 else None

    @property
    def pickup_terms(self) -> tuple[float, float]:
        """结构拾取的比例和偏移。"""
        if len(self.solve) > 6 and isfinite(self.solve[5]) and isfinite(self.solve[6]):
            return self.solve[5], self.solve[6]
        return 1.0, 0.0


@dataclass
class MFERow:
    op: str
    numbers: list[float] = field(default_factory=list)  # 操作数名之外的数值列
    raw: str = ""


@dataclass(frozen=True)
class Polarization:
    unpolarized: bool = True
    jx: float = 0.
    jy: float = 1.
    x_phase: float = 0.
    y_phase: float = 0.
    convert_phase: bool = True
    axis: str = "x"


@dataclass
class Lens:
    path: str = ""
    name: str = ""
    units: str = "MM"
    aperture_type: str = ""      # "EPD" | "OBNA" | "FLOA" | "FNO"（像方 F/#，文件里是 FNUM <值> 0）
    aperture_value: float = 0.0
    fields: list[tuple[float, float, float]] = field(default_factory=list)  # (x, y, weight)，只含有效视场
    #: 各视场的渐晕因子 (VDX, VDY, VCX, VCY, VAN)，与 ``fields`` 一一对应；VDX… 是入瞳的偏心与压缩比，VAN 是切向角。
    vignetting: list[tuple[float, float, float, float, float]] = field(default_factory=list)
    field_type: str = "ANGLE"
    #: 视场归一化（``FTYP`` 第 5 列：0 径向 / 1 矩形；OpticStudio 24.1 存盘实测）。
    field_normalization: str = "radial"
    #: ``FTYP`` 第 3、4 列：有效视场数、有效波长数（WAVM 会多存默认槽位，不能按行数算）。
    num_fields: int = 0
    num_waves: int = 0
    wavelengths: list[tuple[float, float]] = field(default_factory=list)  # (um, weight)，含默认槽位
    primary_wave: int = 1
    ray_aiming: int = 0          # 0 关 / 1 近轴 / 2 实际（RAIM 第 2 列）
    aiming_cache: bool = True
    aiming_robust: bool = False
    aiming_enhanced: bool = False
    afocal_unit: str | None = None
    apodization: str = "Uniform"
    apodization_factor: float = 0.
    telecentric_object: bool = False
    pupil_shift: tuple[float, ...] = ()
    pupil_shift_calibrated: bool = False
    surfaces: list[Surface] = field(default_factory=list)
    num_configs: int = 1
    #: 保存文件时选中的结构（``MNUM`` 第 2 个数）。实测：piA 1 / piB 1 / codex 5，
    #: 与 golden ``info.csv`` 的 ``current_config`` 逐位一致（见 rtc.geometry 模块说明「其它实测事实」）。
    current_config: int = 1
    mce: list[MCEOperand] = field(default_factory=list)
    mfe: list[MFERow] = field(default_factory=list)
    raw: dict[str, str] = field(default_factory=dict)
    environment: Environment = field(default_factory=Environment)
    #: 按 (牌号, 目录表) 查玻璃的函数，算热跟随用；None 时用 rtc.system.catalog()。
    #: 存函数而不是目录对象：deepcopy(lens) 不会连带复制整个玻璃库
    glass_lookup: Callable[[str, list[str]], Any] | None = None
    polarization: Polarization = field(default_factory=Polarization)
    coating_file: str = "COATING.DAT"
    gradium_file: str = "PROFILE.GRD"
    _cells: dict = field(default_factory=dict, repr=False, compare=False)
    _cells_size: int = field(default=-1, repr=False, compare=False)

    tolerances: list[ToleranceRow] = field(default_factory=list)

    def __deepcopy__(self, memo: dict) -> "Lens":
        # glass_lookup 常是后端的绑定方法，deepcopy 默认会连后端和玻璃库一起复制
        clone = object.__new__(type(self))
        memo[id(self)] = clone
        memo[id(self.glass_lookup)] = self.glass_lookup
        for name, value in vars(self).items():
            setattr(clone, name, copy.deepcopy(value, memo))
        return clone

    @property
    def direct_stop_aim(self) -> bool:
        """关闭缓存、首个光学面为居中平面光阑时，近轴发射已命中瞄准点。"""
        if not self.ray_aiming or self.aiming_cache or self.num_configs != 1 or any(self.pupil_shift):
            return False
        if self.aiming_robust or self.aiming_enhanced or self.telecentric_object or self.field_type == "OP3" or self.aperture_type == "CONE":
            return False
        if self.field_type in ("OP2", "OP4") and self.aperture_type != "EPD":
            return False
        if self.aperture_type == "WFNO" and self.field_type != "ANGLE":
            return False
        if len(self.surfaces) < 2 or any(s.has_pose for s in self.surfaces):
            return False
        first = self.surfaces[1]
        return first.is_stop and first.type == "STANDARD" and first.curvature == 0 and not first.solves

    @property
    def global_reference(self) -> int:
        """GLRS 第一列是全局参考面号。"""
        return int(self.raw.get("GLRS", "GLRS 1 0").split()[1])

    @property
    def consider_coordinate_breaks(self) -> bool:
        return self.raw.get("PICB", "PICB 1").split()[1] == "0"

    @property
    def thermal_code(self) -> int:
        """热跟随格的求解码：结构数 + 2（OpticStudio 24.1 存盘实测）。"""
        return self.num_configs + 2

    @property
    def plain_configurations(self) -> bool:
        """多重结构只有厚度行、没有热跟随（旧路径）：其余量全部取 LDE。"""
        return all(row.op in ("THIC", "MOFF") and row.solve_code != self.thermal_code for row in self.mce)

    def row_keys(self) -> list[tuple[str, int, int]]:
        """多重结构的行 (操作数, 面号, Par 号)，按行号顺序。"""
        return [(row.op, row.surface, row.param) for row in self.mce if row.config == 1]

    def operand_cells(self, config: int) -> list[MCEOperand]:
        """按原生行号排列一个结构的单元格，保留每次出现的 TEMP、PRES。"""
        return [row for row in self.mce if row.config == config]

    def cell(self, op: str, surface: int, config: int, param: int = 0) -> MCEOperand | None:
        """结构 config 里这一行的单元格，没有这一行时为 None。"""
        if self._cells_size != len(self.mce):
            self._cells = {(r.op, r.surface, r.param, r.config): r for r in self.mce}
            self._cells_size = len(self.mce)
        return self._cells.get((op, surface, param, config))

    def pickup_cell(self, cell: MCEOperand) -> MCEOperand:
        """按原生配置号和行号找到拾取源；数值可跨列，玻璃引用玻璃。"""
        from .thermal import ThermalUnsupported

        rows = self.operand_cells(cell.source_config)
        if len(cell.solve) < 7 or not all(float(v).is_integer() for v in cell.solve[3:5]) or not all(isfinite(v) for v in cell.solve[5:7]):
            raise ThermalUnsupported(f"invalid {cell.op} pickup record")
        row = int(cell.solve[4])
        if not 1 <= row <= len(rows) or not 1 <= cell.source_config <= self.num_configs:
            raise ThermalUnsupported(f"invalid {cell.op} pickup source row {row} configuration {cell.source_config}")
        source = rows[row - 1]
        if (source.op == "GLSS") != (cell.op == "GLSS"):
            raise ThermalUnsupported(f"{cell.op} pickup from {source.op} row {row} is not supported")
        return source

    def configured(self, config: int) -> "Lens":
        """结构 config 的完整状态：一份没有多重结构行的镜头，面数据和环境都已解析（拾取、热跟随在这里算）。
        追迹、一阶量都读它，所以逐结构的结果和"把同样的值写进单结构镜头"一致。只有厚度行的镜头原样返回，由 :meth:`thickness` 解析。"""
        if self.plain_configurations:
            return self
        from . import thermal

        return thermal.resolve(self, config)

    @property
    def catalogs(self) -> list[str]:
        """``GCAT`` 行列出的玻璃目录，按 OpticStudio 查找牌号的顺序。"""
        return self.raw.get("GCAT", "").split()[1:]

    @property
    def active_wavelengths(self) -> list[tuple[float, float]]:
        """有效波长 (µm, 权重)：``FTYP`` 给出个数时只取前 N 个槽位。"""
        return self.wavelengths[: self.num_waves] if self.num_waves else self.wavelengths

    def import_surface_dat(self, index, path, *, directory=None):
        """导入网格或扩展样条，存盘时数值嵌入 .zmx。directory 可指定用户选择的数据目录。"""
        s = self.surface(index)
        if s.type in ("GRID_SAG", "GRID_PHA"):
            s.grid = GridData.read_dat(path, lens_units=self.units, phase=s.type == "GRID_PHA", grid_directory=directory)
            return
        if s.type != "XCUSPLIN":
            raise ValueError(f"{s.type} does not use a surface DAT file")
        values = []
        with dat_path(path, directory, "Data").open(encoding="ascii") as source:
            for line in source:
                fields = line.split()
                if fields and not fields[0].startswith("!"):
                    if len(values) >= 242:
                        raise ValueError("too many Extended Cubic Spline DAT entries")
                    values.append(float(fields[0]))
        if not values or not all(map(isfinite, values)) or not 4 <= values[0] <= 240 or values[0] != int(values[0]):
            raise ValueError("invalid Extended Cubic Spline point count or sag data")
        if len(values) == 1:
            values.append(1.)
        if values[1] <= 0.:
            raise ValueError("Extended Cubic Spline spacing must be positive")
        s.params = {**{k: v for k,v in s.params.items() if k < 13}, **dict(enumerate(values, 13))}
        s.extra = dict(enumerate(values, 1))

    def export_surface_dat(self, index, path, *, unitflag=0):
        """以 DAT 导出原生网格或扩展样条的参数。网格单位由 unitflag 指定，样条沿用镜头单位。"""
        s = self.surface(index)
        if s.type in ("GRID_SAG", "GRID_PHA") and s.grid is not None:
            s.grid.write_dat(path, lens_units=self.units, unitflag=unitflag, phase=s.type == "GRID_PHA")
            return
        if s.type != "XCUSPLIN" or unitflag != 0:
            raise ValueError(f"{s.type} has no exportable DAT in these units")
        with dat_output(path) as out:
            end = max(14+int(s.params.get(13, 4)), max(s.params, default=0))
            for k in range(13, end+1):
                default = 4. if k == 13 else 1. if k == 14 else 0.
                print(f"{s.params.get(k, default):.17g}", file=out)

    def surface(self, index: int) -> Surface:
        for s in self.surfaces:
            if s.index == index:
                return s
        raise KeyError(f"没有第 {index} 面")

    @property
    def stop_index(self) -> int | None:
        for s in self.surfaces:
            if s.is_stop:
                return s.index
        return None

    def thickness(self, index: int, config: int = 1, _seen=None) -> float:
        """面 index 在结构 config 的厚度：热跟随格按 :mod:`rtc.thermal` 算，没有这一行时取 LDE。

        厚度拾取按源行和源结构取值，再乘比例、加偏移；检测依赖环。
        """
        cell = self.cell("THIC", index, config)
        if cell is None:
            return self.surface(index).thickness
        seen = set() if _seen is None else _seen
        key = (index, config)
        if key in seen:
            from .thermal import ThermalUnsupported

            raise ThermalUnsupported(f"多重结构拾取成环：THIC 面 {index} 结构 {config}")
        seen.add(key)
        if cell.solve_code == self.thermal_code:
            from . import thermal

            return thermal.thickness_cell(self, cell, _seen=seen)
        if cell.solve_code == 2:
            source = self.pickup_cell(cell)
            scale, offset = cell.pickup_terms
            if source.op == "THIC":
                value = self.thickness(source.surface, source.config, seen)
            else:
                from .thermal import _number

                value = _number(self, source, seen)
            return scale * value + offset
        return cell.value


# ---------------------------------------------------------------- 解析

# LDE 之前出现的顶层关键字；第一个 SURF 之后出现的非缩进行一律视为 MFE 行。
HEADER_KEYS = {
    "VERS", "MODE", "NAME", "AUTH", "IWDP", "PFIL", "LANG", "UNIT", "ENPD", "ENVD",
    "GFAC", "GCAT", "RAIM", "EERA", "PUSH", "SDMA", "OMMA", "FTYP", "ROPD", "HYPR", "PICB",
    "XFLN", "YFLN", "FWGN", "VDXN", "VDYN", "VCXN", "VCYN", "VANN", "WAVM", "PWAV",
    "POLS", "GLRS", "GSTD", "NSCD", "COFN", "LUID", "OBNA", "FNUM", "XFLD", "YFLD", "MNUM",
    "MOFF", "MCFG", "TOL", "BLNK", "MKV", "PROT", "JUPN", "USTN", "MCON",
}

# 面孔径行 → 类型码（手册 §14.46 的编号），只收有 OpticStudio 24.1 存盘样本的类型（tests/fixtures/cases/truth.json）：
#   OBSC 0 8 0   圆遮挡       SQAP 3 4 0  矩形孔       SQOB 3 4 0  矩形遮挡
#   ELAP 3 4 0   椭圆孔       ELOB 3 4 0  椭圆遮挡     SPID 0.5 4 0  蜘蛛（臂宽、臂数）
#   OBDC dx dy 是孔径偏心行
# 读入不等于放行：saos 的准入检查按类型码拒绝未对账的类型。
APERTURE_LINES = {"OBSC": 2, "SPID": 3, "SQAP": 4, "SQOB": 5, "ELAP": 6, "ELOB": 7}
# 渐晕因子在文件头按视场逐列排开
VIGNETTING_KEYS = ("VDXN", "VDYN", "VCXN", "VCYN", "VANN")


def _nums(parts: list[str]) -> list[float]:
    out: list[float] = []
    for tok in parts:
        try:
            out.append(float(tok))
        except ValueError:
            out.append(float("nan"))
    return out


def parse(path: str | Path) -> Lens:
    p = Path(path)
    return parse_text(decode_zmx_bytes(p.read_bytes()), path=str(p))


def parse_text(text: str, path: str = "") -> Lens:
    lens = Lens(path=path)

    cur: Surface | None = None
    in_mce = False
    seen_surface = False
    mce_row = re.compile(r"^[A-Z][A-Z0-9_]{3}\s+\d+\s+\d+")

    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        indented = raw_line[:1] in (" ", "\t")
        parts = raw_line.split()
        key = parts[0]

        # ---- 面块内部（缩进行）----
        if indented:
            if cur is None:
                continue
            try:
                if read_record(cur, parts):
                    continue
            except (ValueError, IndexError) as exc:
                raise ValueError(f"surface {cur.index}: invalid solve record {raw_line.strip()}: {exc}") from exc
            if key == "COST":
                _read_coating_layer(cur, parts, raw_line.strip())
                continue
            if key == "TYPE":
                cur.type = parts[1]
            elif key == "CURV":
                cur.curvature = float(parts[1])
                if len(parts) > 2:
                    try:
                        cur.solve_radius = int(float(parts[2]))
                    except ValueError:
                        cur.solve_radius = 0
            elif key == "CONI":
                cur.conic = float(parts[1])
            elif key == "DISZ":
                cur.thickness = float(parts[1])
                if len(parts) > 2:
                    try:
                        cur.solve_thickness = int(float(parts[2]))
                    except ValueError:
                        cur.solve_thickness = 0
            elif key == "GLAS":
                if parts[1].upper() == "MIRROR":
                    cur.material = Mirror()
                elif parts[1].upper() == "___BLANK":
                    if len(parts) < 6:
                        raise MaterialUnsupported(f"面 {cur.index}: GLAS 模型缺少 nd/Vd")
                    if "material" in cur.solves:
                        cur.material = lens.surface(cur.solves["material"].reference).material
                    else:
                        cur.material = Model(float(parts[4]), float(parts[5]), float(parts[6]) if len(parts) > 6 else 0.0)
                else:
                    if len(parts) > 2 and parts[2] == "4":
                        if len(parts) < 12:
                            raise ValueError("missing glass index or Abbe offset")
                        band = all(.3 <= w <= 2.5 for w, _ in lens.active_wavelengths)
                        cur.material = CatalogOffset(parts[1], float(parts[10]), float(parts[11]), band)
                    else:
                        cur.material = Catalog(parts[1])
            elif key == "DIAM":
                cur.semi_diameter = float(parts[1])
                cur.semi_fixed = len(parts) > 2 and parts[2] == "1"
            elif key == "MEMA":
                cur.mech_semi_diameter = float(parts[1])
                cur.mech_fixed = len(parts) > 2 and parts[2] == "1"
            elif key == "COMM":
                cur.comment = raw_line.strip()[len("COMM"):].strip()
            elif key == "PARM":
                cur.params[int(parts[1])] = float(parts[2])
            elif key == "SCBD":
                if len(parts) == 4 and parts[1:3] == ["3", "3"] and 0 <= int(parts[3]) < cur.index:
                    cur.raw[key] = raw_line.strip()
                    continue
                if len(parts) != 9:
                    raise ValueError(f"surface {cur.index}: invalid SCBD record")
                side, order, mode = map(int, parts[1:4])
                values = tuple(map(float, parts[4:]))
                if side not in (1, 2) or order not in (0, 1) or not all(map(isfinite, values)):
                    raise ValueError(f"surface {cur.index}: invalid SCBD order, side or value")
                if mode == 2 and side == 2:
                    cur.reverse_after = True
                elif mode == 0:
                    setattr(cur, "before" if side == 1 else "after", TiltDecenter(*values, order))
                else:
                    raise NotImplementedError(f"surface {cur.index}: SCBD side {side} mode {mode}")
            elif key == "XDAT":
                # XDAT 是"参数 12 以后"的原样存储（见 rtc.geometry 模块说明）：
                # 同时写进 params，面型代码只认 params，extra 留作原始记录。
                n = int(parts[1])
                v = float(parts[2])
                cur.raw["XDAT"] = "\n".join(filter(None, (cur.raw.get("XDAT"), raw_line.strip())))
                cur.extra[n] = v
                cur.params.setdefault(12 + n, v)
                if len(parts) > 3 and parts[3] == "1":
                    cur.variable_params.add(12 + n)
            elif key in ("GDAT", "GARR"):
                cur.grid_records.append(raw_line.strip())
            elif key == "VPAR":
                cur.variable_params.add(int(parts[1]))
            elif key == "STOP":
                cur.is_stop = True
            elif key == "CLAP" or key == "FLAP":
                # 面孔径。实测格式（OpticStudio 24.1 存盘的例子文件，tests/rtc/fixtures 的样本同样如此）：
                #   CLAP 0 0.125 0   ← 圆孔：最小半径、最大半径、保留位
                #   FLAP 0 0.115 0   ← 浮动孔径：中间那个数与 DIAM 相同
                # 其后的数（偏移）在样本里恒为 0，孔径偏心由单独的 OBDC 行给出。
                nums = _nums(parts[1:])
                cur.aperture_code = 10 if key == "FLAP" else 1
                cur.ap_min = nums[0] if len(nums) > 0 else 0.0
                cur.ap_max = nums[1] if len(nums) > 1 else cur.semi_diameter
                cur.raw[key] = raw_line.strip()
            elif key in APERTURE_LINES:
                cur.aperture_code = APERTURE_LINES[key]
                nums = _nums(parts[1:])
                cur.ap_min = nums[0] if len(nums) > 0 else 0.0
                cur.ap_max = nums[1] if len(nums) > 1 else 0.0
                cur.raw[key] = raw_line.strip()
            elif key == "OBDC":
                nums = _nums(parts[1:])
                cur.ap_dx = nums[0] if len(nums) > 0 else 0.0
                cur.ap_dy = nums[1] if len(nums) > 1 else 0.0
                cur.raw[key] = raw_line.strip()
            else:
                if cur.type == "NONSEQCO" and (key.startswith("NS") or key == "NOID"):
                    cur.component_records.append(raw_line.strip())
                cur.raw[key] = raw_line.strip()
            continue

        # ---- MCE 行 ----
        if in_mce and mce_row.match(raw_line):
            nums = _nums(parts[3:])
            solve = nums[1:]
            row = MCEOperand(
                op=key,
                surface=int(parts[1]),
                config=int(parts[2]),
                value=nums[0] if nums else float("nan"),
                solve=solve,
                raw=raw_line.strip(),
                text=parts[3].strip('"') if key == "GLSS" and len(parts) > 3 else "",
            )
            lens.mce.append(row)
            continue

        # ---- 面块开始 ----
        if key == "SURF":
            cur = Surface(index=int(parts[1]))
            lens.surfaces.append(cur)
            seen_surface = True
            in_mce = False
            continue

        # ---- 顶层关键字 ----
        if key == "NAME":
            lens.name = raw_line.strip()[len("NAME"):].strip()
        elif key == "UNIT":
            lens.units = parts[1]
            lens.raw[key] = raw_line.strip()
        elif key == "ENPD":
            lens.aperture_type, lens.aperture_value = "EPD", float(parts[1])
        elif key == "FLOA":
            # Float By Stop Size：行内没有数值，孔径由光阑面的半口径定（手册 §2.1.1.1）
            lens.aperture_type, lens.aperture_value = "FLOA", 0.0
        elif key == "OBNA":
            if len(parts) > 2 and parts[2] not in ("0", "1"):
                raise ValueError(f"unknown OBNA aperture mode {parts[2]}")
            lens.aperture_type = "CONE" if len(parts) > 2 and parts[2] == "1" else "OBNA"
            lens.aperture_value = float(parts[1])
        elif key == "FNUM":
            # FNUM <值> <0 像方 F/# | 1 近轴工作 F/#>（OpticStudio 24.1 存盘实测，2026-11-06）
            lens.aperture_type, lens.aperture_value = ("WFNO" if len(parts) > 2 and int(float(parts[2])) != 0 else "FNO"), float(parts[1])
        elif key == "FTYP":
            lens.field_type = "ANGLE" if parts[1] == "0" else f"OP{parts[1]}"
            nums = _nums(parts[1:])
            if len(nums) > 3:
                lens.num_fields, lens.num_waves = int(nums[2]), int(nums[3])
            if len(nums) > 4:
                lens.field_normalization = "rectangular" if int(nums[4]) == 1 else "radial"
            lens.raw[key] = raw_line.strip()
        elif key in ("XFLN", "YFLN", "FWGN"):
            lens.raw[key] = raw_line.strip()
        elif key == "WAVM":
            lens.wavelengths.append((float(parts[2]), float(parts[3])))
        elif key == "PWAV":
            lens.primary_wave = int(parts[1])
        elif key == "RAIM":
            lens.ray_aiming = int(parts[2])
            lens.aiming_cache = len(parts) < 5 or parts[4] != "0"
            lens.aiming_robust = len(parts) > 6 and parts[6] != "0"
            lens.raw[key] = raw_line.strip()
        elif key == "EERA":
            lens.aiming_enhanced = len(parts) > 1 and parts[1] != "0"
            lens.raw[key] = raw_line.strip()
        elif key == "PUSH":
            shift = tuple(float(v) for v in parts[1:])
            if len(shift) != 6 or not all(isfinite(v) for v in shift):
                raise ValueError("PUSH requires six finite pupil shift and compression values")
            lens.pupil_shift = shift
            lens.pupil_shift_calibrated = True
        elif key == "TOL":
            lens.tolerances.append(ToleranceRow.parse(raw_line))
        elif key == "TCMM" and lens.tolerances:
            lens.tolerances[-1] = replace(lens.tolerances[-1], comment=raw_line.strip()[4:].strip())
        elif key == "MNUM":
            # MNUM <结构数> <当前结构>：第二个数就是保存文件时选中的结构（实测 piA 1 / codex 5，
            # 与 golden info.csv 的 current_config 一致），不是行数。
            lens.num_configs = int(parts[1])
            lens.current_config = int(parts[2]) if len(parts) > 2 else 1
            in_mce = True
            continue
        elif key == "STOP":
            if cur is not None:
                cur.is_stop = True
        elif key == "BLNK" and seen_surface and not in_mce:
            # 面之后的 BLNK 是评价函数的空行或注释行：要占一个行号，OPGT、DIFF 等按行号引用
            lens.mfe.append(MFERow(op=key, numbers=[], raw=raw_line.strip()))
        elif key == "COFN" and lens.raw.get(key, "").startswith("COFN QF ") and parts[1:2] != ["QF"]:
            continue
        elif key in HEADER_KEYS:
            lens.raw[key] = raw_line.strip()
        elif seen_surface:
            # 第一个 SURF 之后的非缩进行 = MFE 操作数
            lens.mfe.append(MFERow(op=key, numbers=_nums(parts[1:]), raw=raw_line.strip()))
        else:
            lens.raw[key] = raw_line.strip()

    for s in lens.surfaces:
        if s.type == "GRID_PHA":
            s.curvature = s.conic = 0.
        if s.type in ("GRID_SAG", "GRID_PHA") and s.grid_records:
            s.grid = GridData.from_native(s.grid_records)
            s.grid_records = []
    _system_settings_from_raw(lens)
    _coatings_from_raw(lens)
    _polarization_from_raw(lens)
    _fields_from_raw(lens)
    _environment_from_raw(lens)
    return lens


def extra_data_records(surface: Surface):
    """生成 XDAT 值并保留每项原有的求解字段。"""
    tails = {}
    for record in surface.raw.get("XDAT", "").splitlines():
        parts = record.split(maxsplit=3)
        tails[int(parts[1])] = parts[3] if len(parts) > 3 else ""
    columns = surface.params.keys() | surface.variable_params | {12 + n for n in surface.extra}
    for col in sorted(n for n in columns if n > 12):
        number = col - 12
        value = surface.params.get(col, surface.extra.get(number, 0.))
        fields = tails.get(number, '0 0 1 0 0 ""').split(maxsplit=1)
        if fields and fields[0] in ("0", "1"):
            fields[0] = str(int(col in surface.variable_params))
        elif not fields and col in surface.variable_params:
            fields = ['1 0 1 0 0 ""']
        yield f"XDAT {number} {value:.17g} {' '.join(fields)}".rstrip()


def _system_settings_from_raw(lens):
    ft = lens.raw.get("FTYP", "").split()
    if len(ft) > 7 and int(ft[7]):
        units = lens.raw.get("UNIT", "").split()
        code = units[6] if len(units) > 6 else "MR"
        if code not in AFOCAL_CODES:
            raise ValueError(f"unknown afocal unit {code}")
        lens.afocal_unit = AFOCAL_CODES[code]
    lens.telecentric_object = len(ft) > 2 and int(ft[2]) == 1
    parts = lens.raw.get("GFAC", "GFAC 0 0").split()
    if len(parts) != 3 or parts[2] not in ("0", "1", "2"):
        raise ValueError("invalid GFAC apodization record")
    factor = float(parts[1])
    if not isfinite(factor) or factor < 0:
        raise ValueError("apodization factor must be finite and nonnegative")
    lens.apodization = ("Uniform", "Gaussian", "CosineCubed")[int(parts[2])]
    lens.apodization_factor = factor


def _read_coating_layer(surface, parts, line):
    if len(parts) < 8:
        raise ValueError("invalid COST record")
    number = int(parts[1])
    values = tuple(float(parts[i]) for i in (3, 5, 7))
    if number <= 0 or not all(map(isfinite, values)):
        raise ValueError("invalid coating layer number or setting")
    surface.coating_layers[number] = values
    surface.coating_pickups |= any(int(parts[i]) not in (0, 1) for i in (2, 4, 6))
    previous = surface.raw.get("COST")
    surface.raw["COST"] = f"{previous}\n  {line}" if previous else line


def catalog_filenames(row: str) -> list[str]:
    """COFN 的引号文件名行优先于旧版空格分隔格式。"""
    return re.findall(r'"([^"]*)"', row) if row.startswith("COFN QF ") else row.split()[1:]


def _coatings_from_raw(lens: Lens) -> None:
    row = lens.raw.get("COFN", "")
    if row:
        names = catalog_filenames(row)
        if names:
            lens.coating_file = names[0]
        if len(names) > 3 and names[3]:
            lens.gradium_file = names[3]
    for surface in lens.surfaces:
        surface.coating = " ".join(surface.raw.get("COAT", "").split()[1:])


def _polarization_from_raw(lens: Lens) -> None:
    row = lens.raw.get("POLS", "").split()[1:]
    if row:
        values = [float(v) for v in row]
        if not 5 <= len(values) <= 7 or not all(map(isfinite, values)):
            raise ValueError("invalid POLS record")
        unpolarized, jx, jy, xp, yp = values[:5]
        convert = values[5] if len(values) > 5 else 1
        axis = values[6] if len(values) > 6 else 0
        if axis not in (0, 1, 2) or min(jx, jy) < 0:
            raise ValueError("invalid POLS axis or amplitude")
        lens.polarization = Polarization(bool(unpolarized), jx, jy, xp, yp, bool(convert), "xyz"[int(axis)])


def _environment_from_raw(lens: Lens) -> None:
    fields = lens.raw.get("ENVD", "").split()
    if not fields:
        return
    if len(fields) < 3:
        raise MaterialUnsupported("ENVD 至少须包含温度和压力")
    try:
        t, p = float(fields[1]), float(fields[2])
        if len(fields) > 3:
            adjust = int(fields[3]) != 0
        else:
            versions = lens.raw.get("VERS", "").split()
            if len(versions) < 2:
                raise MaterialUnsupported("缺少 ENVD 开关时须有 VERS，不能猜测修正状态")
            version = int(versions[1])
            adjust = version < 50915 or t != 20.0 or p != 1.0 or any(row.op in ("TEMP", "PRES") for row in lens.mce)
        lens.environment = Environment(t, p, adjust)
    except (ValueError, OverflowError) as exc:
        raise MaterialUnsupported("ENVD/VERS 数值格式无效") from exc


def _fields_from_raw(lens: Lens) -> None:
    """XFLN/YFLN/FWGN 三行按列组成视场表，只取 ``FTYP`` 声明的个数。"""
    xs = _nums(lens.raw.get("XFLN", "").split()[1:])
    ys = _nums(lens.raw.get("YFLN", "").split()[1:])
    ws = _nums(lens.raw.get("FWGN", "").split()[1:])
    count = lens.num_fields or max(len(xs), len(ys), 1)

    def pick(vals: list[float], i: int, default: float) -> float:
        return vals[i] if i < len(vals) else default

    lens.fields = [(pick(xs, i, 0.0), pick(ys, i, 0.0), pick(ws, i, 1.0)) for i in range(count)]
    columns = [_nums(lens.raw.get(key, "").split()[1:]) for key in VIGNETTING_KEYS]
    lens.vignetting = [tuple(pick(col, i, 0.0) for col in columns) for i in range(count)]
