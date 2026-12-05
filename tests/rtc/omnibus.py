"""全覆盖案例：把所有面型和孔径串进少数几个系统，用来锁定 rtc 重构前后的行为。

这些镜头只求光线走得通，不是好设计，也没有 OpticStudio 真值；是否正确由 tests/fixtures/cases/truth.json 回答。
一个系统只能有一种孔径类型、瞄准方式和光阑位置，所以按这些互斥设置分成多个模式。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from rtc import zmx
from rtc.grid_data import GridData
from rtc.material import GlassCatalog
from rtc.material.types import Catalog, Mirror, Model
from rtc.system import OpticalSystem

LENSES = Path(__file__).parent / "fixtures" / "lenses"
CROWN = Model(1.5168, 64.17)
FLINT = Model(1.62, 36.4)
FIELDS = [(0.0, 0.0, 1.0), (0.0, 3.0, 1.0), (2.0, 2.0, 1.0)]
WAVES = [(0.4861, 1.0), (0.5876, 1.0), (0.6563, 1.0)]
# 光瞳点：中心、中带、近边缘，x、y 不对称，反转或交换坐标都会变
PUPIL = [(0.0, 0.0), (0.5, 0.0), (0.0, 0.5), (-0.35, 0.35), (0.95, 0.0), (-0.95, 0.0),
         (0.0, 0.95), (0.0, -0.95), (0.6, 0.7), (-0.7, -0.6), (0.1, 0.05), (0.04, -0.09)]


def _surface(index, kind="STANDARD", radius=0.0, thickness=0.0, material=None, conic=0.0, params=None,
             aperture=None, stop=False, semi=0.0) -> zmx.Surface:
    s = zmx.Surface(index=index, type=kind, curvature=1.0 / radius if radius else 0.0, conic=conic,
                    thickness=thickness, params=dict(params or {}), is_stop=stop, semi_diameter=semi)
    s.material = material
    if aperture:
        s.aperture_code, s.ap_min, s.ap_max = aperture[:3]
        s.ap_dx, s.ap_dy = aperture[3:] if len(aperture) > 3 else (0.0, 0.0)
    return s


def _lens(surfaces, *, aperture=("EPD", 10.0), aiming=0, fields=None, field_type="ANGLE", object_distance=float("inf")) -> zmx.Lens:
    fields = list(fields or FIELDS)
    lens = zmx.Lens(aperture_type=aperture[0], aperture_value=aperture[1], fields=fields, field_type=field_type,
                    num_fields=len(fields), num_waves=len(WAVES), wavelengths=list(WAVES), primary_wave=2, ray_aiming=aiming)
    lens.vignetting = [(0.0,) * 5 for _ in fields]
    lens.surfaces = [zmx.Surface(index=0, thickness=object_distance), *surfaces]
    return lens


def _refractive(stop_semi: float = 3.0) -> list[zmx.Surface]:
    """折射全面型：每个面带一种孔径。面 7 是光阑。"""
    return [
        _surface(1, radius=60.0, thickness=3.0, material=CROWN, conic=-0.5, aperture=(1, 0.0, 4.9)),
        _surface(2, "EVENASPH", radius=-200.0, thickness=2.0, params={1: 1e-4, 2: 2e-6}, aperture=(2, 0.0, 0.4)),
        _surface(3, "BICONICX", radius=80.0, thickness=2.0, material=FLINT, conic=0.1, params={1: 70.0, 2: 0.2},
                 aperture=(4, 4.2, 3.8, 0.2, -0.1)),
        _surface(4, "BICONICZ", radius=-150.0, thickness=2.0, conic=-0.2,
                 params={1: -140.0, 2: 0.1, 14: 2e-4, 15: 1e-6, 30: -1e-4, 32: 3e-7},
                 aperture=(5, 0.5, 0.4, 0.3, 0.0)),
        _surface(5, "TOROIDAL", radius=90.0, thickness=2.0, material=CROWN, conic=0.05, params={1: 0.0, 2: 1e-4, 3: 1e-6},
                 aperture=(6, 4.1, 3.6, 0.1, 0.0)),
        _surface(6, "BICONICX", radius=-300.0, thickness=1.5, params={1: 0.0, 2: 0.0}, aperture=(7, 0.5, 0.3, 0.0, 0.2)),
        _surface(7, thickness=3.0, stop=True, semi=stop_semi, aperture=(10, 0.0, stop_semi)),
        _surface(8, radius=-40.0, thickness=2.5, material=FLINT, aperture=(3, 0.15, 4.0, 0.1, 0.0)),
        _surface(9, radius=-25.0, thickness=4.0),
        _surface(10, "PARAXIAL", thickness=30.0, params={1: 80.0, 2: 1.0}),
        _surface(11),
    ]


def _reflective(stop: int = 1) -> list[zmx.Surface]:
    """三次反射（奇数次，方向符号翻转）后接玻璃和理想透镜，负厚度。"""
    surfaces = [
        _surface(1, radius=-400.0, thickness=-150.0, material=Mirror(), conic=-1.0, aperture=(2, 0.0, 2.0)),
        _surface(2, "EVENASPH", radius=-200.0, thickness=100.0, material=Mirror(), params={2: 1e-9}),
        _surface(3, "BICONICX", radius=-900.0, thickness=-60.0, material=Mirror(), params={1: -1000.0, 2: 0.0}),
        _surface(4, radius=50.0, thickness=-3.0, material=CROWN),
        _surface(5, radius=30.0, thickness=-20.0),
        _surface(6, "PARAXIAL", thickness=-30.0, params={1: 200.0, 2: 1.0}),
        _surface(7),
    ]
    surfaces[stop - 1].is_stop = True
    surfaces[stop - 1].semi_diameter = 8.0
    return surfaces


def _diffractive() -> list[zmx.Surface]:
    """二元面和 Fresnel 面串联的几何与光程回归。"""
    return [
        _surface(1, "BINARY_2", radius=80.0, thickness=3.0, material=CROWN, stop=True, semi=5.0,
                 params={0: 1.0, 1: 2e-5, 2: 1e-7, 13: 2.0, 14: 10.0, 15: -60.0, 16: 4.0}),
        _surface(2, "FRESNELS", radius=-120.0, thickness=4.0, params={1: 1e-5, 2: 1e-7}),
        _surface(3, radius=-80.0, thickness=40.0, material=None),
        _surface(4),
    ]


def _diffractive_before_stop() -> list[zmx.Surface]:
    """光阑在二元面和 Fresnel 面之后：相位的光焦度要进光瞳传递。"""
    return [
        _surface(1, "BINARY_2", radius=30.0, thickness=4.0, material=CROWN, params={0: 1.0, 13: 2.0, 14: 5.0, 15: -80.0, 16: 6.0}),
        _surface(2, "FRESNELS", radius=-120.0, thickness=4.0, params={2: 1e-7}),
        _surface(3, thickness=30.0, stop=True, semi=2.0),
        _surface(4),
    ]


SERIES = {
    "radial": [
        ("ODDASPHE", {3: 2e-6}, 3), ("XASPHERE", {13: 3, 14: 5., 17: 1e-4}, 17),
        ("XOSPHERE", {13: 5, 14: 5., 19: -2e-4}, 19), ("QED_TYPE", {14: 4, 15: 5., 18: .0005}, 18),
        ("SUPERCON", {13: 2, 14: .0002, 15: 1e-5}, 15), ("CONJUGAT", {3: -200., 6: -230.}, 3),
        ("IRREGULA", {1: .02, 5: .0003, 8: 8.}, 5), ("TILTSURF", {1: .002}, 1)],
    "zernike": [
        ("FZERNSAG", {13: 9, 14: 6., 23: .0004}, 23), ("SZERNSAG", {13: 11, 14: 6., 25: -.0002}, 25),
        ("AZERNSAG", {0: 1, 13: .2, 14: 9, 15: 6., 24: .0001}, 24),
        ("BICONICZ", {0: 1, 1: -150., 3: 6, 4: 6., 50: .0002}, 50),
        ("TOROIDAL", {1: 120., 13: 4, 14: 6., 18: -.0003}, 18)],
    "freeform": [
        ("XPOLYNOM", {13: 8, 14: 6., 22: .0003}, 22), ("OFFAXISCF", {13: .5, 14: 4, 15: 6., 19: .0003}, 19),
        ("QFREEFORM", {3: 8, 4: 6., 14: -.0002, 47: .00017}, 47), ("CHEBYSHV", {1: 3, 2: 3, 3: 8., 4: 8., 17: .00002}, 17),
        ("PARAX_XY", {1: .002, 2: .003}, 2), ("POLYNOMI", {1: .013, 3: 3e-7, 5: -.01, 8: -1e-9}, 1)],
    "sampled": [
        ("GRID_SAG", {1: 1e-5}, 1), ("GRID_PHA", {0: 1, 1: .05}, 1),
        ("CUSPLINE", {2: .0003, 5: -.0002}, 5),
        ("XCUSPLIN", {13: 8, 14: 1., 17: .0002, 21: -.0001}, 17),
        ("PERIODIC", {1: .002, 2: .1, 3: .07}, 2),
        ("ODDCOSIN", {14: .0001, 29: 1, 30: 6., 31: .0001, 32: 2., 33: 2.}, 31)],
    "ray_matrix": [("ABCDSURF", {1: 1.02, 2: .04, 3: -.003, 4: .97, 5: 1.03, 8: 1.}, 2),
                   ("RETROREF", {}, 0)],
    "alternate_even": [("ALTERNAT", {1: 3e-4, 2: -1e-6}, 1)],
    "alternate_odd": [("ALTERNAO", {2: 3e-4, 3: -2e-5}, 2)],
    "ruled": [
        ("RGRATING", {13: 4, 14: 5., 15: 3., 16: -.12}, 16),
        ("ELLIGRAT", {1: .01, 2: -1, 3: .013, 4: .017, 5: 64., 6: .6, 7: -.05}, 3),
        ("ELLIGRA2", {1: .012, 2: 1, 3: .013, 4: .017, 5: 64., 6: 6.5}, 4),
        ("VARLSGRT", {1: 1, 2: 140., 3: .88, 4: .891, 5: .55}, 3),
        ("TOROGRAT", {1: 72., 2: .025, 3: -1}, 2)],
    "facets": [
        ("CFRESNEL", {13: 1, 14: -.02, 16: -.001}, 16),
        ("XFRESNEL", {2: 2e-5, 13: 1, 14: .01, 16: .0008}, 2),
        ("GEN_FRES", {13: 5, 14: 4., 17: .02, 19: -.01}, 19)],
    "zoned": [
        ("BINARY_3", {3: 1.5, 4: 5., 5: 1, 6: -1, 13: 1, 15: .04}, 15),
        ("BINARY_4", {1: 1, 2: 1, 3: 1, 13: 4., 14: -230., 16: 1, 18: .06}, 18),
        ("ZONEPLAT", {2: 1.2, 3: .545, 13: 2, 14: .02, 15: .04}, 15)],
    "phase": [
        ("DGRATING", {1: .005, 2: 1}, 1), ("BINARY_1", {0: 1, 13: 6, 14: 6., 20: .6}, 20),
        ("BINARY_2", {0: 1, 13: 2, 14: 6., 16: .8}, 16), ("FZERNPHA", {0: 1, 13: 4, 14: 6., 18: -.1}, 18),
        ("SZERNPHA", {0: 1, 13: 4, 14: 6., 18: .08}, 18), ("AZERNPHA", {0: 1, 1: 1, 2: .2, 13: 4, 14: 6., 18: .05}, 18),
        ("HOLOGRM1", {3: -500., 4: .02, 6: -520., 7: .532, 8: 1}, 4),
        ("HOLOGRM2", {3: -500., 4: -.03, 6: 520., 7: .532, 8: -1}, 4)],
}


def _series(group):
    surfaces = []
    for i, (kind, params, variable) in enumerate(SERIES[group], 1):
        radius = 0. if kind in ("CONJUGAT", "TILTSURF", "PARAX_XY", "GRID_PHA", "POLYNOMI", "BINARY_4", "ZONEPLAT") else (-1.)**(i+1)*200.
        surf = _surface(i, kind, radius=radius, thickness=2., material=CROWN if i % 2 else None,
                        stop=i == 1, semi=6., params=params)
        if kind in ("GRID_SAG", "GRID_PHA"):
            yy, xx = np.mgrid[2:-3:-1, -2:3]
            data = np.zeros((5, 5, 5))
            amplitude = .0001 if kind == "GRID_SAG" else .1
            data[..., 0] = amplitude*xx*yy
            data[..., 1] = amplitude*yy/3.
            data[..., 2] = amplitude*xx/3.
            data[..., 3] = amplitude/9.
            surf.grid = GridData(5, 5, 3., 3., .2, -.1, data)
        if variable:
            surf.variable_params.add(variable)
        surfaces.append(surf)
    surfaces[-1].thickness = 40.
    surfaces.append(_surface(len(surfaces)+1))
    return _lens(surfaces, aperture=("EPD", 4.), fields=[(0., 0., 1.), (1., 2., 1.)])


GRIN_SERIES = {
    "polynomial": [
        ("GRINSUR2", {2: 2.48, 3: -.023}, ""),
        ("GRINSUR4", {2: 1.54, 4: -.008, 6: -.014, 7: .001}, ""),
        ("GRINSUR5", {2: 1.56, 3: -.012, 9: .001}, ""),
        ("GRINSU10", {2: 1.57, 3: -.005, 4: -.009}, ""),
        ("GRINSU12", {2: 3, 3: 1.55, 7: -.003, 8: -.007}, ""),
        ("GRINSUR1", {2: 1.54, 3: -.004}, "")],
    "catalog": [
        ("GRINSUR6", {}, "ARS10"),
        ("GRINSUR8", {2: .5, 8: 3.}, "G14SFN"),
        ("GRINSUR9", {2: .001, 3: -.002}, "SLS-2.0"),
        ("GRINSUR7", {2: 1.54, 3: 40., 4: -.003}, ""),
        ("GRINSUR3", {2: 1.55, 3: -.009, 6: .001}, "")],
}


def _grin_series(group):
    surfaces = []
    for kind, params, glass in GRIN_SERIES[group]:
        i = len(surfaces) + 1
        surfaces.append(_surface(i, kind, radius=56., thickness=.82, semi=1.,
                                 params={1: .16, **params}, material=Catalog(glass) if glass else None,
                                 stop=i == 1))
        surfaces.append(_surface(i + 1, radius=-75., thickness=.3))
    surfaces[-2].variable_params.add(3)
    surfaces[-1].thickness = 3.
    surfaces.append(_surface(len(surfaces) + 1))
    return _lens(surfaces, aperture=("EPD", .45), fields=[(0., 0., 1.), (.4, .2, 1.)])


def _fixture(name: str) -> Callable[[], zmx.Lens]:
    return lambda: zmx.parse(LENSES / name)


def tilted_lens() -> zmx.Lens:
    """偏心光阑的局部坐标经过断点、折射面反转和显式面后变换。"""
    first = _surface(1, thickness=4.0)
    coordinate_break = _surface(2, "COORDBRK", thickness=2.0, params={1: 0.4, 2: -0.3, 3: 2.0, 4: -3.0, 5: 4.0})
    front = _surface(3, radius=35.0, thickness=3.0, material=CROWN)
    front.before = zmx.TiltDecenter(decenter_y=0.3, tilt_x=1.25, order=1)
    front.reverse_after = True
    back = _surface(4, radius=-45.0, thickness=6.0)
    stop = _surface(5, thickness=18.0, stop=True, semi=2.0)
    stop.before = zmx.TiltDecenter(decenter_x=-0.5, tilt_y=5.0)
    stop.after = zmx.TiltDecenter(decenter_y=0.2, tilt_x=2.0, tilt_z=3.0, order=1)
    return _lens([first, coordinate_break, front, back, stop, _surface(6)], aperture=("FLOA", 0.0), aiming=2)


@dataclass(frozen=True)
class Mode:
    name: str
    build: Callable[[], zmx.Lens]
    unverified: bool = False
    #: 这些面至少要首挡一条光线，否则案例没有判别力
    clips: tuple[int, ...] = ()


MODES = [
    Mode("refractive_epd", lambda: _lens(_refractive()), clips=(1, 2, 3, 4, 5, 6, 7, 8)),
    Mode("refractive_epd_real", lambda: _lens(_refractive(), aiming=2), clips=(1, 2, 3, 4, 5, 6, 7, 8)),
    Mode("refractive_fno", lambda: _lens(_refractive(), aperture=("FNO", 4.0)), clips=(2, 4, 6, 8)),
    Mode("refractive_fno_real", lambda: _lens(_refractive(), aperture=("FNO", 4.0), aiming=2), clips=(2, 4, 6, 8)),
    Mode("refractive_float", lambda: _lens(_refractive(), aperture=("FLOA", 0.0)), clips=(2, 4, 6, 8)),
    Mode("refractive_float_real", lambda: _lens(_refractive(), aperture=("FLOA", 0.0), aiming=2), clips=(2, 4, 6, 8)),
    Mode("refractive_obna_finite", lambda: _lens(_refractive(), aperture=("OBNA", 0.025), aiming=2, object_distance=200.0,
                                                 fields=[(0.0, 0.0, 1.0), (0.0, 5.0, 1.0), (3.0, 3.0, 1.0)], field_type="OP1"),
         unverified=True, clips=(1, 2, 3, 4, 5, 8)),
    Mode("refractive_epd_finite_paraxial", lambda: _lens(_refractive(), aiming=1, object_distance=200.0,
                                                         fields=[(0.0, 0.0, 1.0), (0.0, 5.0, 1.0), (3.0, 3.0, 1.0)], field_type="OP1"),
         unverified=True, clips=(2, 3, 4, 5, 7, 8)),
    # 角度视场的物点由入瞳位置定，变量和波长都经由它进发射
    Mode("refractive_obna_finite_angle", lambda: _lens(_refractive(), aperture=("OBNA", 0.025), object_distance=200.0,
                                                       fields=[(0.0, 0.0, 1.0), (0.0, 5.0, 1.0), (3.0, 3.0, 1.0)]), unverified=True),
    Mode("refractive_obna_finite_angle_real", lambda: _lens(_refractive(), aperture=("OBNA", 0.025), aiming=2, object_distance=200.0,
                                                            fields=[(0.0, 0.0, 1.0), (0.0, 5.0, 1.0), (3.0, 3.0, 1.0)]), unverified=True),
    Mode("reflective_epd", lambda: _lens(_reflective(), aperture=("EPD", 30.0), fields=[(0.0, 0.0, 1.0), (0.0, 0.3, 1.0), (0.2, 0.2, 1.0)]),
         clips=(1,)),
    Mode("reflective_float_real", lambda: _lens(_reflective(stop=2), aperture=("FLOA", 0.0), aiming=2,
                                                fields=[(0.0, 0.0, 1.0), (0.0, 0.3, 1.0), (0.2, 0.2, 1.0)]), clips=(1,)),
    Mode("diffractive_epd", lambda: _lens(_diffractive(), fields=[(0.0, 0.0, 1.0), (0.0, 2.0, 1.0), (1.0, 1.0, 1.0)])),
    Mode("diffractive_before_stop", lambda: _lens(_diffractive_before_stop(), aperture=("EPD", 4.0),
                                                  fields=[(0.0, 0.0, 1.0), (0.0, 2.0, 1.0), (1.0, 1.0, 1.0)])),
    Mode("piA", _fixture("piA-r012.zmx")),
    Mode("piB", _fixture("piB-r007.zmx")),
    Mode("codex", _fixture("codex-r017.zmx")),
    Mode("tilted_real", tilted_lens),
    *(Mode(f"series_grin_{group}", lambda group=group: _grin_series(group)) for group in GRIN_SERIES),
    *(Mode(f"series_{group}", lambda group=group: _series(group)) for group in SERIES),
]
BY_NAME = {m.name: m for m in MODES}


def systems(mode: Mode) -> dict[int, OpticalSystem]:
    """主波长和第 1 波长各一个系统：非主波长要沿用主波长的入瞳。"""
    lens = mode.build()
    waves = lens.active_wavelengths
    primary = lens.primary_wave
    chosen = sorted({primary, 1})
    glasses = GlassCatalog(Path(__file__).parents[1] / "fixtures" / "rtc" / "grin" / "catalog") if mode.name.startswith("series_grin_") else None
    return {w: OpticalSystem(lens, wavelength_um=waves[w - 1][0], glasses=glasses, allow_unverified=mode.unverified) for w in chosen}


def field_points(lens: zmx.Lens, system: OpticalSystem) -> list[tuple[float, float]]:
    sx, sy = system._field_scale()
    return [(x / sx if sx else 0.0, y / sy if sy else 0.0) for x, y, _ in lens.fields]
