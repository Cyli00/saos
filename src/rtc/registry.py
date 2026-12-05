"""操作数登记表：rtc 各模块按 OpticStudio 评价函数一行的参数约定（Int1、Int2、Data1…Data6）登记的操作数。

求值函数收一个 :class:`Request`，返回一个数。参数不适用（面号越界、光线丢失）时抛 ``ValueError``；镜头带了
rtc 还不会算的特征时抛 ``NotImplementedError``。saos 的 rtc 后端把这两种分别报成 BAD_ARGS 与 BACKEND_UNSUPPORTED。

``reconciled`` 表示同名操作数在全部 OpticStudio 回放（含压力变体）上逐值满足 |差| ≤ max(a, 1e-6 × |真值|)。
长度、角度、波前、无量纲分数和百分数的 a 分别为 1e-6 mm、度、波、分数和百分点，弧度及方向余弦用 1e-8。
随像差、视场、光焦度或采样增长的系统性残差仍未对账；距机械孔径边缘 1 nm 以内的光线可归入任一侧。
登记了操作数的模块列在 :data:`PROVIDERS`，第一次查表时按序导入。
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Protocol

if TYPE_CHECKING:
    from . import zmx
    from .system import OpticalSystem

PROVIDERS: tuple[str, ...] = (".operands", ".lens_data", ".surface_data", ".analysis.fans", ".analysis.spot", ".analysis.fieldcurve", ".analysis.colour",
                             ".analysis.cardinal", ".analysis.distortion", ".analysis.sine_condition", ".analysis.biocular",
                             ".analysis.illumination", ".analysis.energy", ".analysis.diffraction_energy", ".analysis.power",
                             ".analysis.zernike", ".analysis.rms", ".analysis.diffraction", ".analysis.huygens",
                             ".analysis.transmission", ".coating_operands", ".analysis.gaussian", ".analysis.skew_gaussian", ".analysis.fiber", ".pop.operands", ".analysis.ray_operands", ".analysis.editor_rows", ".analysis.surface_rows", ".analysis.ghost_rows", ".analysis.huygens_rows", ".tolerance.desens")


class Source(Protocol):
    """求值时的镜头与系统来源，例如 saos 的 rtc 后端。"""

    def lens_view(self) -> zmx.Lens:
        """当前结构解析后的镜头。"""

    def system(self, wave: int) -> OpticalSystem:
        """当前结构下第 wave 个波长（从 1 起）的系统。"""

    def thickness_span(self, first: int, last: int) -> float:
        """各结构上首末面（含两端）之间的总厚度极差。"""


@dataclass(frozen=True)
class Request:
    source: Source
    int1: int
    int2: int
    data: tuple[float, float, float, float, float, float]

    @property
    def lens(self) -> zmx.Lens:
        return self.source.lens_view()

    def wave(self, number: int) -> int:
        """OpticStudio 的波长编号：0 为主波长。"""
        lens = self.lens
        wave = int(number) or lens.primary_wave
        if not 1 <= wave <= len(lens.active_wavelengths):
            raise ValueError(f"wavelength {wave} out of range 1–{len(lens.active_wavelengths)}")
        return wave

    def system(self, number: int = 0) -> OpticalSystem:
        return self.source.system(self.wave(number))


@dataclass(frozen=True)
class Operand:
    name: str
    compute: Callable[[Request], float]
    reconciled: bool
    summary: str


class Registry:
    def __init__(self, providers: tuple[str, ...] = ()):
        self._providers = providers
        self._table: dict[str, Operand] = {}
        self._loaded = False

    def register(self, name: str, *, summary: str, reconciled: bool = False):
        """装饰器：把 ``compute(request) -> float`` 登记为操作数 ``name``。重名报错。"""
        key = name.upper()

        def wrap(compute: Callable[[Request], float]):
            if key in self._table:
                raise ValueError(f"operand {key} is registered twice")
            self._table[key] = Operand(key, compute, bool(reconciled), summary)
            return compute

        return wrap

    def table(self) -> dict[str, Operand]:
        if not self._loaded:
            self._loaded = True
            for module in self._providers:
                importlib.import_module(module, __package__)
        return dict(self._table)

    def evaluate(self, name: str, source: Source, int1: int, int2: int, data) -> float:
        operand = self.table().get(name.upper())
        if operand is None:
            raise KeyError(f"operand {name.upper()} is not registered")
        values = [float(v) for v in data][:6]
        padded = tuple(values + [0.0] * (6 - len(values)))
        return float(operand.compute(Request(source, int(int1), int(int2), padded)))


OPERANDS = Registry(PROVIDERS)
register = OPERANDS.register


def unreconciled_reason(name: str) -> str | None:
    """返回已测到的拒算原因，供评价函数在启动优化前报告。"""
    if name in {"DLTN", "GRMN", "GRMX", "LPTD"} or (len(name) == 4 and name[:2] in {f"I{i}" for i in range(1,7)}
                                                     and name[2:] in ("GT","LT","VA")):
        return "Gradient 1 produces nonzero local indices; rtc cannot trace this medium on this integration base"
    if name in {"MSWA", "MSWN", "MSWS", "MSWT", "MSWX"}:
        return "square-wave harmonic synthesis disagrees with the native sampled MTF at nonzero frequencies"
    if name in ("CEHX", "CEHY"):
        return "Huygens centroid synthesis misses strict relative tolerance near zero; inspect the standalone analysis"
    if name in {"SCUR","SCRV"}:
        return "directional curvature and cancellation near zero differ from the native sag stencil"
    return {
        "FOUC": "requires the saved reference shadowgram; native evaluation returned 9e9 without it",
        "CMFV": "requires a construction lens merit function; native total merit was 9e9 without it",
        "TOLR": "requires the saved tolerance settings and criterion",
        "MECA": "averaging the two traced contrast shears misses native values by up to 5e-11 waves",
        "HYLD": "native high-yield sensitivity weighting is unverified",
    }.get(name)
