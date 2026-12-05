"""用公差表的 Fringe/Standard Zernike 系数更新单个原生矢高面。"""

import math


def apply_zernike(surface, row, value, wave, coefficients=None):
    """写入一组灵敏度或蒙特卡罗矢高系数。显式系数使用镜头长度单位。"""
    if row.op not in ("TEXI", "TEZI"):
        raise ValueError("expected TEXI or TEZI")
    fringe = row.op == "TEXI"
    kind = "FZERNSAG" if fringe else "SZERNSAG"
    low, high = row.int3, row.int2
    if not 2 <= low <= high <= (37 if fringe else 231):
        raise ValueError("invalid Zernike term range")
    original = surface.type
    direct = "FZERNSAG" if fringe else "TOROIDAL"
    if original not in ("STANDARD", "EVENASPH", direct):
        raise NotImplementedError(f"{row.op} on {original} requires a composite add-on surface")

    count = high - low + 1
    if coefficients is None:
        coefficient = value / math.sqrt(count)
        if fringe:
            coefficient *= wave * .0005
        coefficients = [coefficient] * count
    if len(coefficients) != count or not all(map(math.isfinite, coefficients)):
        raise ValueError("one finite coefficient required for each Zernike term")

    params = surface.params
    if original != "FZERNSAG":
        surface.type = direct if original == direct else kind
        params[0] = float(not fringe)
        params[14] = surface.semi_diameter
    terms = max(high, int(params.get(13, 0.))) if original == "FZERNSAG" else high
    params[13] = terms
    params[15] = 0.
    if original == "TOROIDAL":
        for key in tuple(params):
            if key > 14 + terms:
                del params[key]
                surface.variable_params.discard(key)
        for key in tuple(surface.extra):
            if key > 2 + terms:
                del surface.extra[key]
    for n, coefficient in enumerate(coefficients, low):
        col = 14 + n
        initial = params.get(col, 0.) if original == "FZERNSAG" else 0.
        params[col] = initial + coefficient
    surface.extra.update((col-12, v) for col, v in params.items() if col > 12)


IRREGULAR = {"TSDX": 1, "TSDY": 2, "TSTX": 3, "TSTY": 4, "TIRX": 4, "TIRY": 3}


def apply_irregular(surface, row, value, wave, angle=None, *, reset=False):
    """写入面位姿或不规则度。灵敏度首次写入清空名义系数，蒙特卡罗保留名义系数。"""
    op = row.op
    if op not in IRREGULAR and op != "TIRR":
        raise ValueError("expected a surface tilt, decenter or irregularity operand")
    if surface.type not in ("STANDARD", "IRREGULA"):
        raise NotImplementedError(f"{op} on {surface.type} requires a composite add-on surface")
    # 原生灵敏度的 MIN 存档在既有 Irregular 面上保留整份名义位姿。
    if reset and surface.type == "IRREGULA" and op in IRREGULAR and value == row.minimum != row.maximum:
        return
    if op in ("TIRX", "TIRY"):
        if surface.semi_diameter <= 0.:
            raise ValueError("positive clear semi-diameter required to convert tilt runout")
        value = math.degrees(math.atan(value / (2. * surface.semi_diameter)))
    if reset or surface.type == "STANDARD":
        surface.params.update(dict.fromkeys(range(1, 9), 0.))
    surface.type = "IRREGULA"
    surface.semi_fixed = True
    if op == "TIRR":
        surface.params[5] = surface.params[6] = value * wave * .00025
        surface.params[8] = angle or 0.
    else:
        col = IRREGULAR[op]
        surface.params[col] = surface.params.get(col, 0.) + value
