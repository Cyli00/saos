"""按公差行在处方副本上施加有符号扰动。"""

import copy
from dataclasses import replace
import math

from ..material.types import Catalog, CatalogOffset, Model
from ..tools import update_editor
from .groups import surround
from .irregularity import IRREGULAR, apply_irregular, apply_zernike
from .roll import roll
from .rows import Row


GROUP = {"TEDX": 0, "TEDY": 1, "TETX": 2, "TETY": 3, "TETZ": 4}



def _glass(lens, surface, dn, dv):
    spec = surface.material
    if isinstance(spec, Model):
        surface.material = replace(spec, nd=spec.nd + dn, vd=spec.vd + dv)
    elif isinstance(spec, Catalog):
        if isinstance(spec, CatalogOffset):
            dn += spec.nd_offset
            dv += spec.vd_offset
        band = all(.3 <= w <= 2.5 for w, _ in lens.active_wavelengths)
        surface.material = CatalogOffset(spec.name, dn, dv, band)
    else:
        raise ValueError("a glass tolerance requires optical glass")


def _configuration(lens, row, value):
    keys = lens.row_keys()
    if not 1 <= row.int1 <= len(keys) or not 1 <= row.int2 <= lens.num_configs:
        raise ValueError("multi-configuration tolerance cell is out of range")
    op, index, par = keys[row.int1 - 1]
    cell = lens.cell(op, index, row.int2, par)
    if cell is None or op == "GLSS" or cell.solve_code not in (0, 1):
        raise NotImplementedError("tolerance requires an independent numeric multi-configuration cell")
    cell.value += value
    cell.edited = True


def _apply(lens, row, value, wavelength, angle):
    op = row.op
    if op in ("TMCO", "CMCO"):
        _configuration(lens, row, value)
        return
    s = lens.surface(row.int1)
    if op == "TRAD":
        if row.int2 not in (0, 1):
            raise ValueError("invalid radius tolerance unit")
        if row.int2 == 1:
            value *= s.radius / 100.
        if not s.curvature or s.radius + value == 0:
            raise ValueError("radius tolerance requires finite nonzero radii")
        s.curvature = 1 / (s.radius + value)
    elif op in ("TCUR", "TCON", "TTHI", "TSDI"):
        field = {"TCUR": "curvature", "TCON": "conic", "TTHI": "thickness", "TSDI": "semi_diameter"}[op]
        setattr(s, field, getattr(s, field) + value)
        if op == "TTHI" and row.int2 != row.int1:
            lens.surface(row.int2).thickness -= value
    elif op in ("TPAR", "CPAR"):
        if row.int2 < 0:
            raise ValueError("invalid tolerance parameter number")
        s.params[row.int2] = s.params.get(row.int2, 0.) + value
    elif op == "COMP":
        if row.int2 not in (0, 1, 2):
            raise ValueError("invalid compensator code")
        field = ("thickness", "curvature", "conic")[row.int2]
        setattr(s, field, getattr(s, field) + value)
    elif op in ("TIND", "TABB"):
        _glass(lens, s, value if op == "TIND" else 0., value if op == "TABB" else 0.)
    elif op == "TFRN":
        s.curvature += value * wavelength * .001 / s.semi_diameter**2
    elif op in ("TEXI", "TEZI"):
        apply_zernike(s, row, value, wavelength, angle)
    else:
        raise NotImplementedError(f"unsupported tolerance operand {op}")


def perturb_many(lens, changes, *, config=None, monte_carlo=False):
    """各项为 (行, 偏差, 测试波长 µm[, 随机方位角 °])；面号指向原处方。"""
    if lens.units.upper() != "MM":
        raise NotImplementedError("tolerancing requires millimetres")
    result = copy.deepcopy(lens)
    if config is not None:
        if not isinstance(config, int) or not 1 <= config <= result.num_configs:
            raise ValueError("invalid tolerance configuration")
        result.current_config = config
    groups, group_names, rolls = {}, {}, []
    altered = set()
    for row, value, wavelength, *orientation in changes:
        if not math.isfinite(value) or not math.isfinite(wavelength) or wavelength < 0:
            raise ValueError("invalid perturbation or test wavelength")
        if row.op in GROUP:
            first, last = row.int1, row.int2
            if not 1 <= first <= last < len(lens.surfaces)-1:
                raise ValueError("invalid tolerance group range")
            if (first, last) not in groups:
                for a, b in groups:
                    if a <= last and first <= b and not (a <= first and last <= b):
                        raise ValueError("tolerance groups must nest outermost first")
                groups[first, last] = [0.] * 5
                group_names[first, last] = row.op
            groups[first, last][GROUP[row.op]] += value
        elif row.op in ("TRLX", "TRLY", "TRLR"):
            rolls.append((row, value, orientation[0] if orientation else None))
        elif row.op in IRREGULAR or row.op == "TIRR":
            apply_irregular(result.surface(row.int1), row, value, wavelength,
                            orientation[0] if orientation else None, reset=not monte_carlo and row.int1 not in altered)
            altered.add(row.int1)
        else:
            _apply(result, row, value, wavelength, orientation[0] if orientation else None)
    if rolls:
        if len(rolls) > 1 or groups:
            raise NotImplementedError("combined roll and nested element groups")
        row, value, angle = rolls[0]
        return roll(result, row, value, angle=angle)
    if groups:
        return surround(result, groups, group_names, monte_carlo=monte_carlo)
    if any(s.solves for s in result.surfaces):
        update_editor(result)
    return result


def perturb(lens, row: Row, value, *, wavelength=None, config=None):
    """独立施加一项公差。缺省使用主波长，测试波长单位 µm。"""
    wave = lens.active_wavelengths[lens.primary_wave-1][0] if wavelength is None else wavelength
    return perturb_many(lens, [(row, value, wave)], config=config)
