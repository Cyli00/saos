from __future__ import annotations

import copy
from dataclasses import dataclass
from math import isfinite
from typing import Callable

import numpy as np

from . import geometry
from .material.types import Catalog, Environment, Mirror, Model


@dataclass(frozen=True)
class Nominal:

    curvature: float
    semi: float
    mech: float
    params: dict[int, float]
    tce: float


class ThermalUnsupported(ValueError):
    pass


def glass_alpha(spec, tce: float, expansion: Callable[[str], float]) -> float | None:
    if isinstance(spec, Catalog):
        return tce if spec.is_mil or spec.name.endswith(".ZTG") else expansion(spec.name) * 1e-6
    if isinstance(spec, Model):
        return tce
    return None


def surface_alphas(specs: list, tces: list[float], expansion: Callable[[str], float]) -> list[float | None]:
    out: list[float | None] = [None] * len(specs)
    previous_glass = False
    for i in range(1, len(specs)):
        spec = specs[i]
        alpha = glass_alpha(spec, tces[i], expansion)
        if alpha is not None:
            out[i], previous_glass = alpha, True
        elif isinstance(spec, Mirror):
            out[i] = out[i - 1] if previous_glass else tces[i]
        else:
            out[i], previous_glass = (out[i - 1] if previous_glass else None), False
    return out


def _factor(strain: float) -> float:
    f = 1.0 + strain
    if not isfinite(f) or f <= 0.0:
        raise ThermalUnsupported(f"膨胀因子 1 + α·ΔT = {f} 不是正数：温度或膨胀系数超出物理范围")
    return f


def scaled(nominal: Nominal, alpha: float | None, dt: float) -> Nominal:
    if alpha is None:
        return nominal
    f = _factor(alpha * dt)
    return Nominal(nominal.curvature / f, nominal.semi * f, nominal.mech * f,
                   {n: p / f ** (2 * n - 1) for n, p in nominal.params.items()}, nominal.tce)


def _sag(surface, curvature: float, params: dict[int, float], h: float) -> float:
    shape_surface = copy.copy(surface)
    shape_surface.curvature = curvature
    shape_surface.params = dict(surface.params) | params
    value = float(np.ravel(geometry.make(shape_surface).sag(np.array([0.0]), np.array([float(h)]))[0])[0])
    if not np.isfinite(value):
        raise ThermalUnsupported(f"面 {surface.index}: 半径 {h} 处没有矢高，算不出热跟随间隔")
    return value


def _contact(surface, nominal: Nominal, target: Nominal, alpha: float | None, dt: float, b: float, on_barrel: bool = False) -> tuple[float, float]:
    z = _sag(surface, nominal.curvature, nominal.params, nominal.semi)
    if nominal.semi < nominal.mech and not on_barrel:
        h = nominal.semi * (1.0 + (alpha or 0.0) * dt)
    else:
        h = nominal.semi * (1.0 + b)
    return z, _sag(surface, target.curvature, target.params, h)


def gap_thickness(front, back, front_nominal: Nominal, back_nominal: Nominal, alphas: tuple[float | None, float | None],
                  t: float, dt: float) -> float:
    b = _factor(front_nominal.tce * dt) - 1.0
    z1, z1p = _contact(front, front_nominal, scaled(front_nominal, alphas[0], dt), alphas[0], dt, b)
    z2, z2p = _contact(back, back_nominal, scaled(back_nominal, alphas[1], dt), alphas[1], dt, b, on_barrel=front.index == 0)
    return (t + z2 - z1) * (1.0 + b) - z2p + z1p


GEOMETRY_OPS = {"THIC": "thickness", "CRVT": "curvature", "CONN": "conic", "SDIA": "semi_diameter", "MCSD": "mech_semi_diameter"}
SUPPORTED_OPS = frozenset(GEOMETRY_OPS) | {"PRAM", "GLSS", "TEMP", "PRES", "CHZN", "MOFF"}
FIXED, VARIABLE, CONFIG_PICKUP = 0, 1, 2


def _base(lens, op: str, index: int, param: int) -> float:
    if op == "TEMP":
        return lens.environment.temperature
    if op == "PRES":
        return lens.environment.pressure
    if op == "CHZN":
        return 0.0
    s = lens.surface(index)
    return s.params.get(param, 0.0) if op == "PRAM" else getattr(s, GEOMETRY_OPS[op])


def _literal(lens, op: str, index: int, config: int, param: int = 0, _seen: set | None = None) -> float:
    cell = lens.cell(op, index, config, param)
    if cell is None:
        return _base(lens, op, index, param)
    return _number(lens, cell, _seen)


def _number(lens, cell, _seen=None):
    op, index, config = cell.op, cell.surface, cell.config
    code = cell.solve_code
    if code == lens.thermal_code:
        raise ThermalUnsupported(f"{op} 面 {index} 结构 {config}: 热跟随的源必须是固定值或变量")
    if op == "THIC":
        return lens.thickness(index, config, _seen)
    if code in (FIXED, VARIABLE):
        return cell.value
    if code != CONFIG_PICKUP:
        raise ThermalUnsupported(f"{op} 面 {index} 结构 {config}: 求解码 {code} 没有规则")
    seen = set() if _seen is None else _seen
    key = id(cell)
    if key in seen:
        raise ThermalUnsupported(f"多重结构拾取成环：{op} 面 {index} 结构 {config}")
    seen.add(key)
    scale, offset = cell.pickup_terms
    src = lens.pickup_cell(cell)
    return scale * _number(lens, src, seen) + offset


def _glass_cell(lens, index: int, config: int):
    seen = set()
    while (cell := lens.cell("GLSS", index, config)) is not None and cell.solve_code == CONFIG_PICKUP:
        if (index, config) in seen:
            raise ThermalUnsupported(f"多重结构拾取成环：GLSS 面 {index} 结构 {config}")
        seen.add((index, config))
        source = lens.pickup_cell(cell)
        index, config = source.surface, source.config
    return cell


def _material(lens, index: int, config: int):
    cell = _glass_cell(lens, index, config)
    if cell is None:
        return lens.surface(index).material
    return Catalog(cell.text.upper()) if cell.text else None


def _nominal(lens, index: int, config: int) -> Nominal:
    s = lens.surface(index)
    params = {n: _literal(lens, "PRAM", index, config, n) for n in s.params}
    return Nominal(_literal(lens, "CRVT", index, config), _literal(lens, "SDIA", index, config),
                   _literal(lens, "MCSD", index, config), params, s.tce * 1e-6)


def _environments(lens):
    environments = {}
    for c in range(1, lens.num_configs + 1):
        environment = Environment(_literal(lens, "TEMP", 0, c), _literal(lens, "PRES", 0, c), lens.environment.adjust)
        environments[c] = environment
        for cell in lens.operand_cells(c):
            if cell.op == "TEMP":
                environment = Environment(_number(lens, cell), environment.pressure, environment.adjust)
            elif cell.op == "PRES":
                environment = Environment(environment.temperature, _number(lens, cell), environment.adjust)
            else:
                environments[c, cell.op, cell.surface, cell.param] = environment
    return environments


def _temperature_change(lens, row, environments):
    if environments is None:
        environments = _environments(lens)
    key = row.op, row.surface, row.param
    return environments[row.config, *key].temperature - environments[row.source_config, *key].temperature


def _expansion(lens) -> Callable[[str], float]:
    lookup = lens.glass_lookup
    if lookup is None:
        from .system import catalog

        lookup = catalog().get

    def get(name: str) -> float:
        glass = lookup(name, lens.catalogs)
        if glass.ignore_expansion:
            raise ThermalUnsupported(f"{name}: 目录里标了忽略热膨胀，这条路径没有 OpticStudio 真值")
        return glass.tce

    return get


def _alphas(lens, config: int) -> list[float | None]:
    ordered = sorted(lens.surfaces, key=lambda s: s.index)
    return surface_alphas([_material(lens, s.index, config) for s in ordered], [s.tce * 1e-6 for s in ordered], _expansion(lens))


def thickness_cell(lens, cell, alphas: list[float | None] | None = None, _seen: set | None = None, environments=None) -> float:
    source, index = cell.source_config, cell.surface
    if alphas is None:
        alphas = _alphas(lens, source)
    s = lens.surface(index)
    t = _literal(lens, "THIC", index, source, _seen=_seen)
    dt = _temperature_change(lens, cell, environments)
    spec = _material(lens, index, source)
    if isinstance(spec, (Catalog, Model)):
        return t * _factor(alphas[index] * dt)
    return gap_thickness(s, lens.surface(index + 1), _nominal(lens, index, source), _nominal(lens, index + 1, source),
                         (alphas[index], alphas[index + 1]), t, dt)


def thermal_value(lens, row, alphas: list[float | None], environments=None) -> float:
    if row.op == "THIC":
        return thickness_cell(lens, row, alphas, environments=environments)
    source, index = row.source_config, row.surface
    dt = _temperature_change(lens, row, environments)
    target = scaled(_nominal(lens, index, source), alphas[index], dt)
    if row.op == "CRVT":
        return target.curvature
    if row.op == "SDIA":
        return target.semi
    if row.op == "MCSD":
        return target.mech
    if row.op == "PRAM":
        return target.params.get(row.param, 0.0)
    raise ThermalUnsupported(f"{row.op} 面 {index}: 这一行没有热跟随规则")


def _cell_value(lens, row, alphas: dict[int, list[float | None]], environments) -> float:
    if row.solve_code != lens.thermal_code:
        return _number(lens, row)
    source = row.source_config
    if source not in alphas:
        alphas[source] = _alphas(lens, source)
    return thermal_value(lens, row, alphas[source], environments)


def resolve(lens, config: int):
    from dataclasses import replace

    if not 1 <= config <= max(1, lens.num_configs):
        raise ValueError(f"结构号 {config} 超出 1–{lens.num_configs}")
    bad = sorted({row.op for row in lens.mce} - SUPPORTED_OPS)
    if bad:
        raise ThermalUnsupported(f"多重结构操作数 {bad} 没有接入")
    surfaces = [copy.copy(s) for s in lens.surfaces]
    for s in surfaces:
        s.params = dict(s.params)
    by_index = {s.index: s for s in surfaces}
    alphas: dict[int, list[float | None]] = {}
    environments = _environments(lens)
    for row in lens.mce:
        if row.config != config or row.op in ("MOFF", "TEMP", "PRES"):
            continue
        if row.op == "CHZN":
            if row.value:
                raise ThermalUnsupported(f"面 {row.surface} 结构 {config}: rtc 没有切边区（CHZN {row.value}）")
            continue
        target = by_index[row.surface]
        if row.op == "GLSS":
            target.material = _material(lens, row.surface, config)
            local = environments[config, row.op, row.surface, row.param]
            target.local_environment = local if local != environments[config] else None
            continue
        value = _cell_value(lens, row, alphas, environments)
        if row.op == "PRAM":
            target.params[row.param] = value
        else:
            setattr(target, GEOMETRY_OPS[row.op], value)
            if row.op == "SDIA":
                target.semi_fixed = True
            elif row.op == "MCSD":
                target.mech_fixed = True
    return replace(lens, surfaces=surfaces, mce=[], num_configs=1, current_config=1, environment=environments[config], _cells={}, _cells_size=-1)


def refresh(lens) -> None:
    alphas: dict[int, list[float | None]] = {}
    environments = _environments(lens)
    for row in lens.mce:
        code = row.solve_code
        if code == lens.thermal_code and row.op not in ("GLSS", "CHZN"):
            row.value = _cell_value(lens, row, alphas, environments)
            row.edited = True
        elif code == lens.thermal_code and row.op == "CHZN":
            row.value = 0.0
        elif code == CONFIG_PICKUP and row.op == "GLSS":
            source = _glass_cell(lens, row.surface, row.config)
            if source is not None and source.text != row.text:
                row.text, row.edited = source.text, True
        elif code == CONFIG_PICKUP and row.op != "MOFF":
            value = _cell_value(lens, row, alphas, environments)
            if value != row.value:
                row.value, row.edited = value, True


def _clear_radius(s) -> float:
    return min(s.semi_diameter, s.ap_max) if s.aperture_code == 1 and s.ap_max > 0 else s.semi_diameter


def _element_mech(ordered: list, alphas: list[float | None]) -> dict[int, float]:
    out: dict[int, float] = {}
    group: list = []

    def close() -> None:
        if group:
            shared = not any(s.aperture_code not in (0, 1) for s in group)
            top = max(_clear_radius(s) for s in group)
            out.update({s.index: top if shared else s.semi_diameter for s in group})
            group.clear()

    for s in ordered[1:-1]:
        i = s.index
        if isinstance(s.material, (Catalog, Model)) or (isinstance(s.material, Mirror) and group):
            group.append(s)
        elif group:
            group.append(s)
            close()
        elif alphas[i] is not None:
            out[i] = _clear_radius(s)
    close()
    return out


def make(lens, temperatures: list[float], tce: float) -> None:
    from dataclasses import replace as _replace

    from .zmx import MCEOperand

    if lens.mce:
        raise ThermalUnsupported("镜头已经有多重结构行，不能再生成热结构")
    if not temperatures:
        raise ThermalUnsupported("至少要一个非标称温度")
    ordered = sorted(lens.surfaces, key=lambda s: s.index)
    env = lens.environment
    lens.num_configs, lens.current_config = 1 + len(temperatures), 1
    lens.environment = _replace(env, adjust=True)
    for s in ordered[1:-1]:
        s.raw["TCED"] = f"TCED {float(tce):.12E} 0 0"
        s.solves.pop("thickness", None)
    alphas = _alphas(lens, 1)
    mechs = _element_mech(ordered, alphas)
    count = lens.num_configs
    rows: list = []
    row_number = 0

    def add(op, surface, values, *, param=0, text="", variable=False, follow=True):
        nonlocal row_number
        row_number += 1
        for c, value in enumerate(values, 1):
            code = (VARIABLE if variable else FIXED) if c == 1 or not follow else (CONFIG_PICKUP if op == "GLSS" else lens.thermal_code)
            scale = 0.0 if op == "GLSS" else 1.0
            source_row = row_number if c > 1 and follow else 1
            rows.append(MCEOperand(op=op, surface=surface, config=c, value=value, raw="", text=text, edited=True,
                                   solve=[code, param, 0, 1, source_row, scale, 0.0, 0, float("nan"), 0]))

    add("TEMP", 0, [env.temperature, *temperatures], follow=False)
    add("PRES", 0, [env.pressure] * count, follow=False)
    same = lambda v: [float(v)] * count
    if isfinite(ordered[0].thickness):
        add("THIC", 0, same(ordered[0].thickness))
    for s in ordered[1:-1]:
        i = s.index
        if alphas[i] is None:
            add("THIC", i, same(s.thickness), variable="VDSZ" in s.raw)
            s.raw.pop("VDSZ", None)
            s.semi_fixed = True
            continue
        add("CRVT", i, same(s.curvature), variable=s.solve_radius == 1)
        add("THIC", i, same(s.thickness), variable="VDSZ" in s.raw)
        if isinstance(s.material, Catalog):
            add("GLSS", i, same(float("nan")), text=s.material.name)
        add("SDIA", i, same(s.semi_diameter))
        add("CHZN", i, same(0.0))
        if not s.mech_fixed:
            s.mech_semi_diameter = mechs.get(i, s.semi_diameter)
        add("MCSD", i, same(s.mech_semi_diameter))
        if s.type.upper() == "EVENASPH":
            for n in range(1, 9):
                add("PRAM", i, same(s.params.get(n, 0.0)), param=n, variable=n in s.variable_params)
                s.params.setdefault(n, 0.0)
        s.solve_radius = 0
        s.raw.pop("VDSZ", None)
        s.variable_params = set()
        s.semi_fixed = s.mech_fixed = True
    lens.mce = rows
    lens._cells_size = -1
    refresh(lens)
    bad = [(r.op, r.surface, r.config) for r in rows if r.op != "GLSS" and not isfinite(r.value)]
    if bad:
        raise ThermalUnsupported(f"热跟随算出非有限值：{bad[:4]}")


ASPHERE_ROWS = 8


def _renumber(lens, old_cells) -> None:
    new_number = {id(cell): j for j, cell in enumerate(lens.operand_cells(1), 1)}
    for row in lens.mce:
        if row.solve_code in (CONFIG_PICKUP, lens.thermal_code) and len(row.solve) > 4:
            source = int(row.solve[4])
            if 1 <= source <= len(old_cells) and id(old_cells[source - 1]) in new_number:
                row.solve[4] = new_number[id(old_cells[source - 1])]
                row.edited = True


def follows(lens, index: int) -> bool:
    return any(r.op == "CRVT" and r.surface == index and r.solve_code == lens.thermal_code for r in lens.mce)


def add_asphere_rows(lens, index: int) -> None:
    from .zmx import MCEOperand

    old = lens.operand_cells(1)
    at = max(k for k, r in enumerate(lens.mce) if r.op == "MCSD" and r.surface == index) + 1
    count = lens.num_configs
    rows = [MCEOperand(op="PRAM", surface=index, config=c, value=0.0, raw="", edited=True,
                       solve=[FIXED if c == 1 else lens.thermal_code, n, 0, 1, 1, 1.0, 0.0, 0, float("nan"), 0])
            for n in range(1, ASPHERE_ROWS + 1) for c in range(1, count + 1)]
    lens.mce[at:at] = rows
    lens._cells_size = -1
    _renumber(lens, old)
    for row in rows:
        if row.config > 1:
            row.solve[4] = lens.row_keys().index(("PRAM", index, row.param)) + 1


def drop_asphere_rows(lens, index: int) -> None:
    old = lens.operand_cells(1)
    lens.mce[:] = [r for r in lens.mce if not (r.op == "PRAM" and r.surface == index)]
    lens._cells_size = -1
    _renumber(lens, old)
