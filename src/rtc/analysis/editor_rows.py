"""评价函数的固定参数列、扩展数据列和表面热膨胀系数。"""

from functools import partial

from ..registry import register


def editor_value(request, column, sense):
    try:
        surface = request.lens.surface(request.int1)
    except KeyError as exc:
        raise ValueError(f"surface {request.int1} does not exist") from exc
    if column == "TC":
        actual = surface.tce
    elif column == "XD":
        if request.int2 < 1:
            raise ValueError("expected a positive extra-data number")
        actual = surface.params.get(request.int2 + 12, surface.extra.get(request.int2, 0.))
    else:
        actual = surface.params.get(column, 0.)
    if sense == "GT":
        return min(actual, 0.)
    if sense == "LT":
        return max(actual, 0.)
    return actual


for _column in (*range(1, 9), "TC", "XD"):
    _prefix = f"P{_column}" if isinstance(_column, int) else _column
    for _sense in ("VA", "GT", "LT"):
        register(_prefix + _sense, summary="Surface parameter, thermal expansion or extra-data column; Int1 = surface.",
                 reconciled=True)(partial(editor_value, column=_column, sense=_sense))
