"""镀膜属性操作数：每个被选中层的厚度倍率、折射率偏置或消光偏置。"""

from functools import partial

from .coating import lens_catalog
from .registry import register

FAMILIES = {"CM": (0, "thickness multiplier"), "CI": (1, "index offset"), "CE": (2, "extinction offset")}
BOUNDARIES = {family + op: direction for family in FAMILIES for op, direction in (("GT", ">"), ("LT", "<"))}


def components(lens, name, surface, layer):
    """返回目标值截断前的各层实际值。边界操作数的零面号/层号表示所有面/层。"""
    if not (0 <= surface < len(lens.surfaces)) or layer < 0:
        raise ValueError(f"{name}: invalid coating surface or layer")
    single = name.endswith("VA")
    if single:
        surface = max(1, surface)
    elif surface == 0:
        layer = 0
    values = []
    catalog = lens_catalog(lens)
    for row in lens.surfaces:
        if (surface and row.index != surface) or not row.coating:
            continue
        if row.coating_pickups:
            raise NotImplementedError("coating layer pickups")
        stack = catalog.coatings.get(row.coating.upper())
        if stack is None:
            raise NotImplementedError(f"unavailable layer data for {row.coating}")
        if not isinstance(stack, tuple) or not stack:
            continue
        numbers = sorted({item.number for item in stack})
        selected = (min(max(1, layer), numbers[-1]),) if single or layer else numbers
        for number in selected:
            settings = row.coating_layers.get(number, (1., 0., 0.))
            values.append((f"{row.index} layer {number}", settings[FAMILIES[name[:2]][0]]))
    return values


def _compute(name, request):
    rows = components(request.system().lens, name, request.int1, request.int2)
    if name.endswith("VA"):
        return rows[0][1] if rows else 0.
    clip = min if name.endswith("GT") else max
    return sum(clip(0., value) for _, value in rows)


for family, (_, label) in FAMILIES.items():
    for suffix in ("GT", "LT", "VA"):
        op = family + suffix
        register(op, summary=f"Coating {label}, Surf and Layr.", reconciled=True)(partial(_compute, op))
