from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real


class MaterialUnsupported(NotImplementedError):
    pass


class MaterialInvalid(ValueError):
    pass


def _finite(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, Real) and math.isfinite(value)


@dataclass(frozen=True)
class Environment:
    temperature: float = 20.0
    pressure: float = 1.0
    adjust: bool = False

    def __post_init__(self):
        if not _finite(self.temperature) or self.temperature <= -273.15:
            raise MaterialInvalid(f"环境温度须为高于绝对零度的有限数：{self.temperature}")
        if not _finite(self.pressure) or self.pressure < 0:
            raise MaterialInvalid(f"环境压力须为非负有限数：{self.pressure}")
        if not isinstance(self.adjust, bool):
            raise MaterialInvalid("Adjust Index 须为布尔值")


@dataclass(frozen=True)
class Catalog:
    name: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name.strip():
            raise MaterialInvalid("目录材料须有非空名称")
        object.__setattr__(self, "name", self.name.strip().upper())


    @property
    def is_mil(self) -> bool:
        return len(self.name) == 6 and self.name.isascii() and self.name.isdecimal()


@dataclass(frozen=True)
class CatalogOffset(Catalog):
    nd_offset: float
    vd_offset: float
    dispersive: bool = True

    def __post_init__(self):
        super().__post_init__()
        if not all(_finite(v) for v in (self.nd_offset, self.vd_offset)):
            raise MaterialInvalid("glass offsets must be finite")


@dataclass(frozen=True)
class Model:
    nd: float
    vd: float
    dpgf: float = 0.0

    def __post_init__(self):
        if not all(_finite(v) for v in (self.nd, self.vd, self.dpgf)) or self.nd <= 0:
            raise MaterialInvalid("模型玻璃须有有限 nd/Vd/dPgF，且 nd > 0")
        for name in ("nd", "vd", "dpgf"):
            object.__setattr__(self, name, float(getattr(self, name)))


@dataclass(frozen=True)
class Mirror:

    name: str = "MIRROR"


MaterialSpec = Catalog | Model | Mirror | None


def material_spec(value) -> MaterialSpec:
    if value is None or isinstance(value, (Catalog, Model, Mirror)):
        return value
    if isinstance(value, str):
        if value.strip().upper() == "MIRROR":
            return Mirror()
        return Catalog(value) if value.strip() else None
    if isinstance(value, dict) and {"nd", "vd"} <= value.keys() and not value.keys() - {"nd", "vd", "dpgf"}:
        return Model(value["nd"], value["vd"], value.get("dpgf", 0.0))
    raise MaterialInvalid("材料须为目录名、空气空串、MIRROR，或含 nd/vd 和可选 dpgf 的有限数值字典")
