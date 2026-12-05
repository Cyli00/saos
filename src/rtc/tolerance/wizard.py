"""按光学面、玻璃间隔及元件的实际范围生成公差编辑器行。"""

import math
from dataclasses import dataclass, replace

from ..material import as_model
from ..system import catalog
from ..tools import effective_focal_length
from .rows import Row


@dataclass(frozen=True)
class _Settings:
    StartAt: int = 1
    StartAtSurface: int = 1
    StopAtSurface: int = 0
    TestWavelength: float = .6328
    IsSEQToleranceWizard: bool = True
    IsFocusCompensationUsed: bool = True
    IsSurfaceRadiusUsed: bool = True
    SurfaceRadiusUnitType: str = "Default"
    SurfaceRadius: float = .2
    SurfaceRadiusFringes: float = 1.
    SurfaceRadiusPercent: float = .5
    IsSurfaceThicknessUsed: bool = True
    SurfaceThickness: float = .2
    IsSurfaceDecenterXUsed: bool = True
    IsSurfaceDecenterYUsed: bool = True
    SurfaceDecenterX: float = .2
    SurfaceDecenterY: float = .2
    IsSurfaceTiltXUsed: bool = True
    IsSurfaceTiltYUsed: bool = True
    SurfaceTiltXUnitType: str = "Default"
    SurfaceTiltYUnitType: str = "Default"
    SurfaceTiltX: float = .2
    SurfaceTiltY: float = .2
    SurfaceTiltXDegrees: float = .2
    SurfaceTiltYDegrees: float = .2
    IsSurfaceSandAIrregularityUsed: bool = True
    SurfaceSandAIrregularityFringes: float = .2
    IsSurfaceZernikeIrregularityUsed: bool = False
    SurfaceZernikeIrregularityFringes: float = .2
    IsElementDecenterXUsed: bool = True
    IsElementDecenterYUsed: bool = True
    ElementDecenterX: float = .2
    ElementDecenterY: float = .2
    IsElementTiltXUsed: bool = True
    IsElementTiltYUsed: bool = True
    ElementTiltXDegrees: float = .2
    ElementTiltYDegrees: float = .2
    IsIndexUsed: bool = True
    Index: float = .001
    IsIndexAbbePercentageUsed: bool = True
    IndexAbbePercentage: float = 1.


def _range_row(op, i, j, limit, third=0):
    return Row(op, i, j, -limit, limit, third)


def _section(rows, title):
    rows = list(rows)
    if rows:
        rows[0] = replace(rows[0], comment=f"Default {title}.")
    return rows


def _focus_limit(lens):
    if lens.raw.get("MODE") == "MODE NSC":
        return 5e8
    focal = abs(effective_focal_length(lens))
    if not math.isfinite(focal):
        return 5e8
    if focal == 0.:
        return 0.
    decade = 10. ** math.floor(math.log10(focal))
    if focal < 2.5 * decade:
        return .05 * decade
    if focal < 5. * decade:
        return .1 * decade
    return .2 * decade


def _elements(surfaces, first, stop, image):
    i = first
    while i < min(stop, image):
        s = surfaces[i]
        if s.mirror:
            yield i, i
        elif s.material is not None:
            j = i + 1
            while j < image and surfaces[j].material is not None and not surfaces[j].mirror:
                j += 1
            if j <= stop and j < image:
                yield i, j
            i = j
        i += 1


def _element_rows(i, j, settings):
    for motion, prefix in (("Decenter", "TED"), ("Tilt", "TET")):
        for axis in "XY":
            field = f"Element{motion}{axis}"
            if getattr(settings, f"Is{field}Used"):
                limit = getattr(settings, field + ("Degrees" if motion == "Tilt" else ""))
                yield _range_row(prefix + axis, i, j, limit)


def _surface_rows(s, settings):
    standard = s.type == "STANDARD" and not settings.IsSurfaceZernikeIrregularityUsed
    j = 0 if standard else s.index
    for axis in "XY":
        field = f"SurfaceDecenter{axis}"
        if getattr(settings, f"Is{field}Used"):
            yield _range_row(("TSD" if standard else "TED") + axis, s.index, j, getattr(settings, field))
    for axis, cross in (("X", "Y"), ("Y", "X")):
        field = f"SurfaceTilt{axis}"
        if not getattr(settings, f"Is{field}Used"):
            continue
        degrees = getattr(settings, field + "UnitType") == "Degrees"
        value = getattr(settings, field + ("Degrees" if degrees else ""))
        if standard:
            op = ("TST" if degrees else "TIR") + axis
        elif degrees:
            op = "TET" + axis
        else:
            if s.semi_diameter <= 0.:
                raise ValueError("positive clear semi-diameter required to convert tilt runout")
            op = "TET" + cross
            value = math.degrees(value / (2. * s.semi_diameter))
        yield _range_row(op, s.index, j, value)


def wizard(lens, settings=None, **overrides) -> list[Row]:
    """生成完整的 TDE 行表。设置键沿用 ZOS-API 的 ToleranceSettings 属性名。

    焦距落在 1、2.5 或 5 乘以十的整数次幂的浮点舍入范围内时，原生 COMP 限值可能落在相邻台阶。
    """
    surfaces = lens.surfaces
    image = len(surfaces) - 1
    values = dict(settings or {})
    values.update(overrides)
    w = replace(_Settings(StopAtSurface=image), **values)
    if lens.units.upper() != "MM":
        raise NotImplementedError("tolerance wizard calibrated in millimeters")
    if not 1 <= w.StartAtSurface <= w.StopAtSurface <= image:
        raise ValueError("invalid tolerance wizard surface range")
    if w.SurfaceRadiusUnitType not in ("Default", "Fringes", "Percent"):
        raise ValueError("invalid tolerance wizard radius units")
    if any(unit not in ("Default", "Degrees") for unit in (w.SurfaceTiltXUnitType, w.SurfaceTiltYUnitType)):
        raise ValueError("invalid tolerance wizard tilt units")
    if not math.isfinite(w.TestWavelength) or w.TestWavelength <= 0:
        raise ValueError("positive test wavelength required")
    if w.StartAt == -1:
        rows = list(lens.tolerances)
    elif 1 <= w.StartAt <= len(lens.tolerances) + 1:
        rows = lens.tolerances[:w.StartAt - 1]
    else:
        raise ValueError("invalid tolerance wizard starting row")
    if w.IsFocusCompensationUsed:
        rows.extend(_section([_range_row("COMP", image - 1, 0, _focus_limit(lens))], "compensator on back focus"))
    rows.extend(_section([Row("TWAV", minimum=w.TestWavelength)], "test wavelength"))
    first, last = w.StartAtSurface, w.StopAtSurface
    selected = range(first, min(last, image - 1) + 1)
    after = []
    medium = None
    for s in surfaces:
        if not s.mirror:
            medium = s.material
        after.append(medium)
    interfaces = [surfaces[i] for i in selected if after[i - 1] != after[i] or surfaces[i].mirror]
    if w.IsSurfaceRadiusUsed:
        radii = []
        for s in interfaces:
            if w.SurfaceRadiusUnitType == "Fringes" or s.curvature == 0.:
                radii.append(_range_row("TFRN", s.index, 0, w.SurfaceRadiusFringes))
            else:
                percent = w.SurfaceRadiusUnitType == "Percent"
                radii.append(_range_row("TRAD", s.index, int(percent), w.SurfaceRadiusPercent if percent else w.SurfaceRadius))
        rows.extend(_section(radii, "radius tolerances"))
    if w.IsSurfaceThicknessUsed:
        thicknesses = []
        for i in selected:
            if i == image - 1 and w.IsFocusCompensationUsed:
                continue
            adjuster = next((j for j in range(i + 1, image) if after[j] is None), image)
            thicknesses.append(_range_row("TTHI", i, adjuster, w.SurfaceThickness))
        rows.extend(_section(thicknesses, "thickness tolerances"))
    for i, j in _elements(surfaces, first, last, image):
        rows.extend(_section(_element_rows(i, j, w), f"element dec/tilt tolerances {i}-{j}"))
    for i in selected:
        s = surfaces[i]
        if after[i - 1] is not None or after[i] is not None:
            rows.extend(_section(_surface_rows(s, w), f"surface dec/tilt tolerances {s.index}"))
    if w.IsSurfaceSandAIrregularityUsed:
        rows.extend(_section((_range_row("TIRR", s.index, 0, w.SurfaceSandAIrregularityFringes) for s in interfaces),
                             "irregularity tolerances"))
    if w.IsSurfaceZernikeIrregularityUsed:
        value = w.SurfaceZernikeIrregularityFringes * w.TestWavelength * .0005
        rows.extend(_section((_range_row("TEZI", s.index, 45, value, 2) for s in interfaces), "irregularity tolerances"))
    glasses = [surfaces[i] for i in selected if not surfaces[i].mirror and surfaces[i].material is not None]
    if w.IsIndexUsed:
        rows.extend(_section((_range_row("TIND", s.index, 0, w.Index) for s in glasses), "index tolerances"))
    if w.IsIndexAbbePercentageUsed:
        rows.extend(_section((_range_row("TABB", s.index, 0,
                                         as_model(s.material, catalog(), lens.catalogs).vd * w.IndexAbbePercentage / 100.)
                              for s in glasses), "Abbe tolerances"))
    return rows
