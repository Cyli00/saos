from __future__ import annotations

import numpy as np

from . import dual as D
from . import facets, forbes, freeform, grating, grid_surface, grin, implicit, kernel, ruled_grating, sampled, surface_series, zernike_sag, zoned
from .zmx import Surface, TiltDecenter


def transform(spec: TiltDecenter | None) -> np.ndarray:
    if spec is None:
        return np.eye(4)
    dx, dy, tx, ty, tz = spec.values()
    a, b, c = np.asarray((tx, ty, tz)) * (np.pi / 180)
    ca, cb, cc = np.cos((a, b, c))
    sa, sb, sc = np.sin((a, b, c))
    rx = np.array(((1, 0, 0), (0, ca, -sa), (0, sa, ca)))
    ry = np.array(((cb, 0, sb), (0, 1, 0), (-sb, 0, cb)))
    rz = np.array(((cc, -sc, 0), (sc, cc, 0), (0, 0, 1)))
    rot = rz @ ry @ rx if spec.order else rx @ ry @ rz
    origin = np.array((dx, dy, 0))
    pose = np.eye(4, dtype=np.result_type(rot, origin))
    pose[:3, :3] = rot
    pose[:3, 3] = rot @ origin if spec.order else origin
    return pose


def inverse_pose(pose):
    inv = np.eye(4, dtype=pose.dtype)
    inv[:3, :3] = pose[:3, :3].T
    inv[:3, 3] = -inv[:3, :3] @ pose[:3, 3]
    return inv


def relative_poses(items, thicknesses=None):
    previous = np.eye(4)
    poses = []
    for k, it in enumerate(items):
        s = it.surface
        spec = s.before
        if it.type == "COORDBRK":
            spec = TiltDecenter(*(s.params.get(i, 0) for i in range(1, 6)), order=int(s.params.get(6, 0) != 0))
        before = transform(spec)
        poses.append(previous @ before)
        after = inverse_pose(before) if s.reverse_after else transform(s.after)
        thickness = it.thickness if thicknesses is None else thicknesses[k]
        previous = after.astype(np.result_type(after, thickness), copy=False)
        if np.isfinite(thickness):
            previous[:3, 3] += previous[:3, 2] * thickness
    return np.array(poses)


def _val(x):
    return x.v if isinstance(x, D.Dual) else x


def _radial(row, params) -> None:
    for i in range(1, 9):
        row[kernel.EVEN + i - 1] = params.get(i, 0.0)


class Shape:

    kind = "?"
    sag_normals = False
    verified = False
    diffractive = False
    opd_supported = True
    mode = kernel.BRACKET

    def __init__(self, surface: Surface):
        self.surface = surface

    def row(self) -> np.ndarray:
        row = np.zeros(kernel.ROW)
        self.fill(row, self.surface.params)
        row[kernel.HAS_EVEN] = float(np.any(row[kernel.EVEN:kernel.XP]))
        row[kernel.HAS_XY] = float(np.any(row[kernel.XP:kernel.FOCAL]))
        return row

    def fill(self, row, params) -> None:
        row[kernel.CX] = row[kernel.CY] = self.surface.curvature
        row[kernel.KX] = row[kernel.KY] = self.surface.conic

    def links(self, field: str, param: int = 0) -> list[tuple[int, float]]:
        if field == "curvature":
            return [(kernel.CX, 1.0), (kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KX, 1.0), (kernel.KY, 1.0)]
        return []

    def sag(self, x, y):
        return kernel.sag(self.row(), x, y)

    def vertex_curvature(self, axis: str):
        return self.surface.curvature

    def petzval_curvature(self):
        return self.vertex_curvature("y")


class Standard(Shape):
    kind = "STANDARD"
    verified = True
    mode = kernel.CONIC


class Gradient(Standard):

    real_paraxial_operand = real_exit_pupil = True

    def paraxial_index(self, x, y, z):
        from .grin_paraxial import paraxial_profile
        if not hasattr(self, "_paraxial_profile"):
            self._paraxial_profile = paraxial_profile(self.profile)
        return grin.interface_index(self._paraxial_profile, x, y, z)

    def paraxial_matrix(self, thickness, axis):
        from .grin_paraxial import transfer, paraxial_profile
        if not hasattr(self, "_paraxial_profile"):
            self._paraxial_profile = paraxial_profile(self.profile)
        key = thickness, axis
        if key not in self._matrices:
            self._matrices[key] = transfer(self._paraxial_profile, thickness, axis)
        return self._matrices[key]

    def __init__(self, surface):
        super().__init__(surface)
        self._matrices = {}
        self.kind = surface.type
        self.profile_kind = grin.KINDS[surface.type]
        self.mode = kernel.BRACKET if self.profile_kind in (5, 9) else kernel.CONIC

    def fill(self, row, params):
        super().fill(row, params)
        if self.profile_kind in (5, 9):
            first = 9 if self.profile_kind == 5 else 2
            row[kernel.XP], row[kernel.YP] = params.get(first, 0.), params.get(first+1, 0.)

    def links(self, field, param=0):
        if field == "param" and ((self.profile_kind == 8 and param == 8) or (self.profile_kind == 12 and param == 2)):
            raise ValueError("a GRIN capping mode or polynomial order cannot be a continuous variable")
        links = super().links(field, param)
        if field == "curvature" and self.profile_kind == 7:
            links.append((-grin.CURVATURE, 1.))
        if field == "param" and 1 <= param <= grin.LAST_PAR[self.profile_kind]:
            if self.profile_kind in (5, 9):
                first = 9 if self.profile_kind == 5 else 2
                if param in (first, first+1):
                    return [(kernel.XP if param == first else kernel.YP, 1.)]
            links.append((-param, 1.))
        return links


class EvenAsphere(Shape):
    kind = "EVENASPH"
    verified = True
    mode = kernel.ASPHERE

    def fill(self, row, params) -> None:
        super().fill(row, params)
        _radial(row, params)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            return [(kernel.EVEN + param - 1, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis: str):
        return self.surface.curvature + 2.0 * self.surface.params.get(1, 0.0)


class ExtendedAsphere(Shape):

    kind = "XASPHERE"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True
    basis = surface_series.EVEN
    first = 15
    count_param = 13
    radius_param = 14
    default_count = 0
    default_radius = 100.0
    limit = 240

    def count(self):
        n = self.surface.params.get(self.count_param, self.default_count)
        if not 0 <= n <= self.limit or n != int(n):
            raise ValueError(f"{self.kind}: maximum term must be an integer in [0, {self.limit}]")
        return int(n)

    def radius(self):
        radius = self.surface.params.get(self.radius_param, self.default_radius)
        return radius if _val(radius) != 0 else self.default_radius

    def row(self):
        n = self.count()
        radius = self.radius()
        if not np.isfinite(radius) or radius <= 0:
            raise NotImplementedError(f"{self.kind}: normalization radius must be positive and finite")
        row = np.zeros(surface_series.COEFF + n)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] += 1
        row[surface_series.COUNT] = n
        row[surface_series.BASIS] = self.basis
        row[surface_series.RADIUS] = radius
        for i in range(n):
            row[surface_series.COEFF + i] = self.surface.params.get(self.first + i, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param":
            if self.first <= param < self.first + self.count():
                return [(surface_series.COEFF + param - self.first, 1.0)]
            if param == self.radius_param:
                return [(surface_series.RADIUS, 1.0)]
            if param == self.count_param:
                raise ValueError(f"{self.kind}: maximum term is a discrete parameter")
        return super().links(field, param)

    def quadratic_term(self, axis):
        return 1

    def vertex_curvature(self, axis):
        term = self.quadratic_term(axis)
        if term > self.count():
            return self.surface.curvature
        radius = self.radius()
        return self.surface.curvature + 2 * self.surface.params.get(self.first + term - 1, 0.0) / (radius * radius)


class ExtendedOddAsphere(ExtendedAsphere):
    kind = "XOSPHERE"
    basis = surface_series.ODD

    def quadratic_term(self, axis):
        return 2


class OddAsphere(ExtendedOddAsphere):
    kind = "ODDASPHE"
    first = 1
    count_param = radius_param = None

    def count(self):
        return 8

    def radius(self):
        return 1.0


class AlternateEven(EvenAsphere):
    kind = "ALTERNAT"
    mode = kernel.ALTERNATE
    analytic_paraxial = True
    opd_supported = False

    def vertex_curvature(self, axis):
        return -self.surface.curvature


class AlternateOdd(OddAsphere):
    kind = "ALTERNAO"
    mode = kernel.ALTERNATE
    opd_supported = False

    def sag(self, x, y):
        row = self.row()
        z, gx, gy = kernel.sag(row, x, y)
        if row[kernel.KY] != 0.:
            row[kernel.KX] = row[kernel.KY] = 0.
            _, gx, gy = kernel.sag(row, x, y)
        w = np.sqrt(1. + gx*gx + gy*gy)
        return z, gx/w, gy/w

    def vertex_curvature(self, axis):
        return -self.surface.curvature


class ExtendedPolynomial(ExtendedAsphere):
    kind = "XPOLYNOM"
    basis = surface_series.XY
    limit = 230

    def quadratic_term(self, axis):
        return 3 if axis == "x" else 5


class QTypeAsphere(ExtendedAsphere):
    kind = "QED_TYPE"
    first = 16
    count_param = 14
    radius_param = 15
    default_count = 2
    default_radius = 1.0
    limit = forbes.MAX_TERMS

    @property
    def basis(self):
        variation = self.surface.params.get(13, 0)
        if variation not in (0, 1):
            raise ValueError("Q-type variation must be 0 (Qbfs) or 1 (Qcon)")
        return surface_series.QCON if variation else surface_series.QBFS

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise ValueError("Q-type variation is a discrete parameter")
        return super().links(field, param)

    def vertex_curvature(self, axis):
        curvature = self.surface.curvature
        if self.basis == surface_series.QBFS:
            n = self.count()
            coefs = np.zeros(n)
            total = sum(self.surface.params.get(self.first + i, 0.0) * forbes.series(coefs, 0., True, i)[0] for i in range(n))
            radius = self.radius()
            curvature += 2 * total / (radius * radius)
        return curvature


class Implicit(ExtendedAsphere):
    first = 1
    count_param = radius_param = None
    param_count = 0

    def count(self):
        return self.param_count if self.count_param is None else super().count()

    def fill(self, row, params):
        pass

    def row(self):
        row = super().row()
        row[surface_series.OFFSET_X] = self.surface.curvature
        row[surface_series.OFFSET_Y] = self.surface.conic
        return row

    def links(self, field, param=0):
        if field == "curvature":
            return [(surface_series.OFFSET_X, 1.0)]
        if field == "conic":
            return [(surface_series.OFFSET_Y, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Superconic(Implicit):
    kind = "SUPERCON"
    basis = implicit.SUPERCONIC
    first = 14
    count_param = 13
    default_count = 1
    real_paraxial_step = True


class Irregular(Implicit):
    kind = "IRREGULA"
    real_exit_pupil = True
    basis = implicit.IRREGULAR
    param_count = 8

    def radius(self):
        if self.surface.semi_diameter <= 0 and any(self.surface.params.get(p, 0) for p in (5, 6, 7)):
            raise NotImplementedError("Irregular aberration amplitudes require the surface clear semi-diameter")
        return self.surface.semi_diameter or 1.0

    def links(self, field, param=0):
        if field == "semi_diameter":
            return [(surface_series.RADIUS, 1.0)]
        return super().links(field, param)


class Conjugate(Implicit):
    kind = "CONJUGAT"
    real_paraxial_step = True
    basis = implicit.CONJUGATE
    param_count = 6

    def row(self):
        row = super().row()
        if not all(row[surface_series.COEFF + i] for i in (2, 5)):
            raise NotImplementedError("Conjugate construction points need nonzero axial distances")
        return row


class OffAxisConic(Implicit):
    kind = "OFFAXISCF"
    basis = freeform.OFFAXIS
    first = 16
    count_param = 14
    radius_param = 15
    default_count = 0
    default_radius = 100.0
    limit = 239

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(13, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param" and param == 13:
            return [(surface_series.EXTRAPOLATE, 1.0)]
        return super().links(field, param)


class QFreeform(Implicit):
    kind = "QFREEFORM"
    basis = freeform.QFREE
    first = 13
    count_param = 3
    radius_param = 4
    default_count = 0
    default_radius = 5.0
    limit = freeform.MAX_POWER

    def power(self):
        return super().count()

    def count(self):
        p = self.power()
        return max(0, (p - 4) // 2 + 1) + sum(2 * ((p - m) // 2 + 1) for m in range(1, p + 1))

    def row(self):
        row = super().row()
        if self.sag_normals:
            row[surface_series.BASIS] = freeform.QFREE_INTERCEPT
        row[surface_series.COUNT] = self.power()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(1, 0.0)
        row[surface_series.OBSCURATION] = self.surface.params.get(2, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(surface_series.EXTRAPOLATE if param == 1 else surface_series.OBSCURATION, 1.0)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        amplitude = freeform.curvature_amplitude(self.surface.params, self.power())
        radius = self.radius()
        return self.surface.curvature + 2 * amplitude / (radius * radius)


class Chebyshev(Shape):
    kind = "CHEBYSHV"
    mode = kernel.CHEBYSHEV
    verified = True
    analytic_paraxial = True

    def row(self):
        from . import chebyshev

        params = self.surface.params
        nx, ny, rx, ry = chebyshev.settings(params)
        n = (nx + 1) * (ny + 1) - 1
        row = np.zeros(surface_series.COEFF + n)
        row[kernel.CX] = row[kernel.CY] = self.surface.curvature
        row[kernel.HAS_XY] = 1
        row[surface_series.BASIS] = surface_series.CHEBYSHEV
        row[surface_series.COUNT], row[surface_series.RADIUS] = nx, ny
        row[surface_series.OFFSET_X], row[surface_series.OFFSET_Y] = rx, ry
        row[surface_series.COEFF:] = [params.get(13 + i, 0.) for i in range(n)]
        return row

    def links(self, field, param=0):
        if field == "curvature":
            return Shape.links(self, field)
        if field == "param":
            if param in (1, 2):
                raise ValueError("Chebyshev orders are discrete")
            if param in (3, 4):
                return [(surface_series.OFFSET_X if param == 3 else surface_series.OFFSET_Y, 1.)]
            if 13 <= param < 13 + (self.surface.params.get(1, 1)+1)*(self.surface.params.get(2, 1)+1)-1:
                return [(surface_series.COEFF + param - 13, 1.)]
        return []


class Polynomial(Shape):
    kind = "POLYNOMI"
    verified = True
    analytic_paraxial = True

    @property
    def mode(self):
        return kernel.BRACKET if self.sag_normals else kernel.POLYNOMIAL

    def fill(self, row, params):
        for j in range(4):
            row[kernel.XP + 2*j + 1] = params.get(1 + j, 0.0)
            row[kernel.YP + 2*j + 1] = params.get(5 + j, 0.0)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            start = kernel.XP if param <= 4 else kernel.YP
            return [(start + 2*((param - 1) % 4) + 1, 1.0)]
        return []

    def vertex_curvature(self, axis):
        return 2 * self.surface.params.get(1 if axis == "x" else 5, 0.0)


class Tilted(Shape):
    kind = "TILTSURF"
    verified = True
    analytic_paraxial = True

    def fill(self, row, params):
        row[kernel.XP] = params.get(1, 0.0)
        row[kernel.YP] = params.get(2, 0.0)

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(kernel.XP if param == 1 else kernel.YP, 1.0)]
        return []

    def vertex_curvature(self, axis):
        return 0.0


class ZernikeStandardSag(ExtendedAsphere):
    kind = "SZERNSAG"
    basis = surface_series.STANDARD
    limit = 231
    default_extrapolate = 1
    centered_parameters = True

    def fill(self, row, params):
        super().fill(row, params)
        _radial(row, params)

    def row(self):
        row = super().row()
        params = self.surface.params
        row[surface_series.EXTRAPOLATE] = params.get(0, self.default_extrapolate)
        if self.centered_parameters:
            row[surface_series.OFFSET_X] = params.get(9, 0.0)
            row[surface_series.OFFSET_Y] = params.get(10, 0.0)
        return row

    def links(self, field, param=0):
        if field == "param":
            if param == 0:
                raise ValueError("Zernike extrapolation is a discrete parameter")
            if self.centered_parameters and param in (9, 10):
                return [(surface_series.OFFSET_X if param == 9 else surface_series.OFFSET_Y, 1.0)]
            if 1 <= param <= 8:
                return [(kernel.EVEN + param - 1, 1.0)]
        return super().links(field, param)

    def defocus_curvature(self):
        if self.count() < 4:
            return 0.0
        scale = 4 if self.basis == surface_series.FRINGE else 4*np.sqrt(3.)
        radius = self.radius()
        return scale*self.surface.params.get(self.first + 3, 0.0)/(radius*radius)

    def vertex_curvature(self, axis):
        return self.surface.curvature + 2*self.surface.params.get(1, 0.0) + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class ZernikeFringeSag(ZernikeStandardSag):
    kind = "FZERNSAG"
    basis = surface_series.FRINGE
    limit = 37


class ZernikeAnnularSag(ZernikeStandardSag):
    kind = "AZERNSAG"
    basis = surface_series.ANNULAR
    limit = 80
    first = 16
    count_param = 14
    radius_param = 15
    centered_parameters = False

    def row(self):
        row = super().row()
        epsilon = self.surface.params.get(13, 0.0)
        if not 0 <= epsilon < 1:
            raise ValueError("annular obscuration must be in [0, 1)")
        row[surface_series.OBSCURATION] = epsilon
        return np.concatenate((row, zernike_sag.annular_recurrence(epsilon)))

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise NotImplementedError("annular obscuration as a design variable")
        return super().links(field, param)

    def defocus_curvature(self):
        return 0.0


class Biconic(Shape):

    kind = "BICONICX"
    verified = True

    def fill(self, row, params) -> None:
        rx = params.get(1, 0.0)
        row[kernel.CX] = 0.0 if rx == 0.0 else 1.0 / rx
        row[kernel.KX] = params.get(2, 0.0)
        row[kernel.CY] = self.surface.curvature
        row[kernel.KY] = self.surface.conic

    def links(self, field, param=0):
        if field == "curvature":
            return [(kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KY, 1.0)]
        if field == "param" and param == 1:
            rx = float(self.surface.params.get(1, 0.0))
            return [(kernel.CX, -1.0 / (rx * rx))] if rx else []
        if field == "param" and param == 2:
            return [(kernel.KX, 1.0)]
        return []

    def vertex_curvature(self, axis: str):
        if axis != "x":
            return self.surface.curvature
        rx = self.surface.params.get(1, 0.0)
        return 0.0 if _val(rx) == 0.0 else 1.0 / rx


class BiconicZernike(ZernikeStandardSag, Biconic):

    kind = "BICONICZ"
    first = 45
    limit = 210
    count_param = 3
    radius_param = 4
    default_radius = 1.
    default_extrapolate = 0
    centered_parameters = False
    @property
    def mode(self):
        return kernel.EXTRAPOLATED_INTERSECTION if self.count() and not self.surface.params.get(0, 0) else kernel.BRACKET

    @property
    def analytic_paraxial(self):
        return self.count() > 0

    def row(self):
        return super().row() if self.count() else Shape.row(self)

    def fill(self, row, params) -> None:
        Biconic.fill(self, row, params)
        for i in range(1, 17):
            row[kernel.XP + i - 1] = params.get(12 + i, 0.0)
            row[kernel.YP + i - 1] = params.get(28 + i, 0.0)

    def links(self, field, param=0):
        if field == "param" and 13 <= param <= 28:
            return [(kernel.XP + param - 13, 1.0)]
        if field == "param" and 29 <= param <= 44:
            return [(kernel.YP + param - 29, 1.0)]
        if field == "param" and (param == 0 or param >= 3):
            return ExtendedAsphere.links(self, field, param)
        return Biconic.links(self, field, param)

    def vertex_curvature(self, axis: str):
        return Biconic.vertex_curvature(self, axis) + 2.0 * self.surface.params.get(14 if axis == "x" else 30, 0.0) + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class Toroidal(ZernikeStandardSag):

    kind = "TOROIDAL"
    basis = surface_series.TOROIDAL
    centered_parameters = False
    default_extrapolate = 0
    mode = kernel.BRACKET

    @property
    def extended(self):
        return self.count() != 0 or _val(self.surface.params.get(1, 0.0)) != 0.0

    @property
    def analytic_paraxial(self):
        return self.extended

    def row(self):
        if not self.extended:
            return Shape.row(self)
        row = super().row()
        base = [self.surface.curvature, self.surface.conic, *(self.surface.params.get(i, 0.0) for i in range(1, 9))]
        return np.concatenate((row, base))

    def fill(self, row, params):
        if not self.extended:
            row[kernel.CY] = self.surface.curvature
            row[kernel.KY] = self.surface.conic
            for i in range(1, 8):
                row[kernel.YP + 2*i - 1] = params.get(1+i, 0.0)

    def links(self, field, param=0):
        if self.extended:
            end = surface_series.COEFF + self.count()
            if field == "curvature":
                return [(end, 1.)]
            if field == "conic":
                return [(end+1, 1.)]
            if field == "param" and 1 <= param <= 8:
                return [(end+1+param, 1.)]
            return super().links(field, param)
        if field == "curvature":
            return [(kernel.CY, 1.0)]
        if field == "conic":
            return [(kernel.KY, 1.0)]
        if field == "param" and 2 <= param <= 8:
            return [(kernel.YP + 2*(param-1) - 1, 1.0)]
        return []

    def vertex_curvature(self, axis):
        if axis == "x":
            rotation = self.surface.params.get(1, 0.0)
            base = 1 / rotation if _val(rotation) else 0.0
        else:
            base = self.surface.curvature + 2.0*self.surface.params.get(2, 0.0)
        return base + self.defocus_curvature()

    def petzval_curvature(self):
        return self.surface.curvature


class Paraxial(Shape):

    kind = "PARAXIAL"
    verified = True
    mode = kernel.PLANE

    def fill(self, row, params) -> None:
        row[kernel.FOCAL] = params.get(1, 0.0)

    def links(self, field, param=0):
        return [(kernel.FOCAL, 1.0)] if field == "param" and param == 1 else []


class ParaxialXY(Shape):

    kind = "PARAX_XY"
    mode = kernel.ANAMORPHIC
    verified = True
    analytic_paraxial = True

    def fill(self, row, params):
        row[kernel.POWER_X] = params.get(1, 0.)
        row[kernel.POWER_Y] = params.get(2, 0.)

    def links(self, field, param=0):
        if field == "param" and param in (1, 2):
            return [(kernel.POWER_X if param == 1 else kernel.POWER_Y, 1.)]
        return []

    def vertex_curvature(self, axis):
        return 0.


class RetroReflect(Shape):
    real_paraxial_operand = real_paraxial_step = True
    kind = "RETROREF"
    mode = kernel.RETRO
    verified = True
    analytic_paraxial = True

    def row(self):
        return np.zeros(surface_series.COEFF)

    def links(self, field, param=0):
        return []

    def vertex_curvature(self, axis):
        return 0.


class RayMatrix(RetroReflect):
    kind = "ABCDSURF"
    mode = kernel.ABCD
    opd_supported = False

    def row(self):
        return np.concatenate((super().row(), [self.surface.params.get(i, 0.) for i in range(1, 9)]))

    def links(self, field, param=0):
        return [(surface_series.COEFF+param-1, 1.)] if field == "param" and 1 <= param <= 8 else []

    def paraxial(self, height, slope, before, after, axis):
        start = 1 if axis == "x" else 5
        a, b, c, d = (self.surface.params.get(i, 0.) for i in range(start, start+4))
        u = before*slope
        q = (c*height+d*u)/after
        ratio = before/after
        return a*height+b*u, q*ratio/D.sqrt(1.+(1.-ratio*ratio)*q*q)


class PhaseSurface:
    diffractive = True
    mode = kernel.DIFFRACT
    order_param = 0
    unit = 1.0

    def row(self):
        row = super().row()
        row[kernel.HAS_XY] = 0.
        row[kernel.NTERM] = self.count()
        row[kernel.ORDER] = self.unit * self.surface.params.get(self.order_param, 1.)
        return row

    def phase_power(self, wavelength_um):
        return 0.

    def links(self, field, param=0):
        if field == "param" and param == self.order_param:
            raise NotImplementedError("diffraction order is discrete")
        return super().links(field, param)


class Binary2(PhaseSurface, ExtendedAsphere):

    kind = "BINARY_2"

    def fill(self, row, params):
        Shape.fill(self, row, params)
        _radial(row, params)

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 8:
            return [(kernel.EVEN + param - 1, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return EvenAsphere.vertex_curvature(self, axis)

    def phase_power(self, wavelength_um):
        params = self.surface.params
        radius = self.radius()
        return -wavelength_um * 1e-3 / np.pi * params.get(0, 1.) * params.get(15, 0.) / (radius * radius)


class OddCosine(Shape):
    kind = "ODDCOSIN"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True

    def row(self):
        params = self.surface.params
        n = params.get(29, 0.)
        if not 0 <= n <= 6 or n != int(n):
            raise ValueError("Odd Cosine requires 0 to 6 cosine terms")
        row = np.zeros(surface_series.COEFF + 16 + int(n)*4)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] = 1.
        row[surface_series.BASIS] = sampled.COSINE
        row[surface_series.COUNT] = n
        row[surface_series.RADIUS] = params.get(30, 0.)
        row[surface_series.COEFF:] = [params.get(j, 0.) for j in (*range(13, 29), *range(31, 31+int(n)*4))]
        return row

    def links(self, field, param=0):
        if field == "param":
            if 13 <= param <= 28:
                return [(surface_series.COEFF+param-13, 1.)]
            if param == 29:
                raise ValueError("cosine term count is discrete")
            if param == 30:
                return [(surface_series.RADIUS, 1.)]
            if 31 <= param < 31+4*self.surface.params.get(29, 0):
                return [(surface_series.COEFF+16+param-31, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature+2.*self.surface.params.get(14, 0.)


class Periodic(Shape):
    real_paraxial_step = True
    real_paraxial_operand = True
    kind = "PERIODIC"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    verified = True

    def row(self):
        row = np.zeros(surface_series.COEFF + 3)
        row[:kernel.ROW] = super().row()
        row[kernel.HAS_XY] = 1.
        row[surface_series.BASIS] = sampled.PERIODIC
        row[surface_series.COEFF:] = [self.surface.params.get(i, 0.) for i in (1, 2, 3)]
        return row

    def links(self, field, param=0):
        if field == "param" and 1 <= param <= 3:
            return [(surface_series.COEFF+param-1, 1.)]
        return super().links(field, param)

    def vertex_curvature(self, axis):
        p = self.surface.params
        f = p.get(2 if axis == "x" else 3, 0.)
        return self.surface.curvature + 2.*np.pi**2*p.get(1, 0.)*f*f


class CubicSpline(Shape):
    real_paraxial_step = True
    verified = True
    real_paraxial_operand = True
    kind = "CUSPLINE"
    mode = kernel.ASPHERE
    analytic_paraxial = True
    first = 1

    def count(self):
        return 8

    def spacing(self):
        return self.surface.semi_diameter/8.

    @staticmethod
    def moments(values, boundary="clamped"):
        from scipy.interpolate import CubicSpline as Interpolant

        knots = np.arange(len(values))
        return Interpolant(knots, values, bc_type=boundary)(knots, 2)

    def row(self):
        n, step = self.count(), self.spacing()
        if not np.isfinite(step) or step <= 0:
            raise ValueError(f"{self.kind}: expected a positive finite spline spacing")
        vals = np.array([0., *(self.surface.params.get(self.first+i, 0.) for i in range(n))])
        row = np.zeros(surface_series.COEFF+2*(n+1))
        row[kernel.HAS_XY] = 1.
        row[surface_series.EXTRAPOLATE] = float(self.first == 1)
        row[surface_series.BASIS] = sampled.SPLINE
        row[surface_series.RADIUS] = step
        row[surface_series.COUNT] = n
        row[surface_series.COEFF:] = np.concatenate((vals, self.moments(vals)))
        return row

    def sag(self, x, y):
        row = self.row()
        _, zx, zy = kernel.sag(row, x, y)
        first = surface_series.COEFF
        end = first + self.count()+1
        row[end:] = self.moments(row[first:end], "natural")
        return kernel.sag(row, x, y)[0], zx, zy

    def links(self, field, param=0):
        if field == "semi_diameter" and self.first == 1:
            return [(surface_series.RADIUS, .125)]
        n = self.count()
        if field != "param" or not self.first <= param < self.first+n:
            return []
        i = param-self.first+1
        unit = np.zeros(n+1)
        unit[i] = 1.
        return [(surface_series.COEFF+i, 1.), *((surface_series.COEFF+n+1+j, v)
                 for j, v in enumerate(self.moments(unit)) if v)]

    def vertex_curvature(self, axis):
        step = self.spacing()
        return 2.*self.surface.params.get(self.first, 0.)/(step*step)


class ExtendedCubicSpline(CubicSpline):
    real_paraxial_step = False
    real_paraxial_operand = False
    kind = "XCUSPLIN"
    first = 15

    def count(self):
        n = self.surface.params.get(13, 4.)
        if not 4 <= n <= 240 or n != int(n):
            raise ValueError("Extended Cubic Spline requires 4 to 240 points")
        return int(n)

    def spacing(self):
        return self.surface.params.get(14, 1.)

    def links(self, field, param=0):
        if field == "param":
            if param == 14:
                return [(surface_series.RADIUS, 1.)]
            if param == 13:
                raise ValueError("spline point count is discrete")
        return super().links(field, param)


class GridSag(ZernikeStandardSag):
    kind = "GRID_SAG"
    interpolation_param = 0
    verified = True

    def __init__(self, surface, curvature_variables=()):
        super().__init__(surface)
        self.curvature_variables = curvature_variables

    def vertex_curvature(self, axis):
        semi = self.surface.semi_diameter
        if semi <= 0.:
            raise NotImplementedError("Grid Sag paraxial curvature requires a positive clear semi-diameter")
        h = .001*semi
        delta = 1e-6
        ray = np.repeat([-h, h], 5)
        zeros = np.zeros(10)
        x, y = (ray.copy(), zeros) if axis == "x" else (zeros, ray.copy())
        x += np.tile((0., delta, -delta, 0., 0.), 2)
        y += np.tile((0., 0., 0., delta, -delta), 2)
        row = self.row()
        z, zx, zy = kernel.sag(row, x, y)
        if self.curvature_variables:
            size = self.curvature_variables[0][2].d.size
            tangent = np.zeros((size, 10))
            for field, param, variable in self.curvature_variables:
                if field == "semi_diameter":
                    h = .001*variable
                    a = 0 if axis == "x" else 1
                    normal = zx if a == 0 else zy
                    slope = normal
                    if self.surface.grid is not None and self.surface.params.get(self.interpolation_param, 0.) == 1:
                        offsets = np.array([grid_surface.parts(row, u, v, -1) for u, v in zip(x, y)])
                        slope = normal + (offsets[:, 7+a] - offsets[:, 1+a])
                    tangent += variable.d[:, None] * (slope*np.sign(ray)*.001)
                else:
                    for col, weight in self.links(field, param):
                        partial = [kernel._sag_derivative(row, col, *sample)[0]
                                   for sample in zip(x, y, z, zx, zy)]
                        tangent += variable.d[:, None] * (weight*np.asarray(partial))
            z = D.Dual(z, tangent)
        gx = [(z[i+1]-z[i+2])/(x[i+1]-x[i+2]) for i in (0, 5)]
        gy = [(z[i+3]-z[i+4])/(y[i+3]-y[i+4]) for i in (0, 5)]
        s0, s1 = (D.sqrt(1+u*u+v*v) for u, v in zip(gx, gy))
        g0, g1 = gx if axis == "x" else gy
        determinant = (g1-g0)/(s0*s1)
        if abs(determinant.v if isinstance(determinant, D.Dual) else determinant) < 1e-12:
            return 0.*determinant
        dz = z[5]-z[0]
        return 2*(g1-g0)/((2*h+g1*dz)*s0+(2*h+g0*dz)*s1)

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = 1.
        grid = self.surface.grid
        if grid is None:
            return row
        mode = self.surface.params.get(self.interpolation_param, 0.)
        if mode not in ((0, 1, 2) if self.diffractive else (0, 1)):
            raise ValueError(f"{self.kind}: unsupported interpolation mode {mode}")
        row[surface_series.BASIS] = grid_surface.GRID
        if self.sag_normals and not self.diffractive and mode == 1:
            mode = grid_surface.LINEAR_GRADIENT
        nodes = np.where(grid.nodes[:, :, 4:5] != 0., 0., grid.nodes[:, :, :4])
        return np.concatenate((row, [grid.nx, grid.ny, grid.dx, grid.dy, grid.xdec, grid.ydec, mode], nodes.ravel()))

    def links(self, field, param=0):
        if field == "grid":
            grid = self.surface.grid
            if grid is None or not 0 <= param < grid.nx * grid.ny:
                raise ValueError("grid node index is outside the surface")
            if grid.nodes.reshape(-1, 5)[param, 4]:
                return []
            return [(surface_series.COEFF + self.count() + grid_surface.HEADER + 4*param, 1.)]
        return super().links(field, param)


class GridPhase(GridSag):
    verified = True
    kind = "GRID_PHA"
    diffractive = True
    mode = kernel.DIFFRACT
    interpolation_param = 2

    def count(self):
        return 0

    def row(self):
        row = super().row()
        row[kernel.CX:kernel.KY+1] = 0.
        row[surface_series.OBSCURATION] = self.surface.params.get(1, 0.)
        row[kernel.HAS_EVEN] = row[kernel.HAS_XY] = 0.
        row[kernel.NTERM] = float(self.surface.grid is not None)
        row[kernel.ORDER] = self.surface.params.get(0, 1.)
        return row

    def links(self, field, param=0):
        if field == "param":
            if param == 1:
                return [(surface_series.OBSCURATION, 1.)]
            raise ValueError("Grid Phase order and interpolation are discrete")
        return super().links(field, param) if field == "grid" else []

    def vertex_curvature(self, axis):
        return 0.

    def phase_power(self, wavelength_um):
        return 0.


class Binary1(Binary2):
    kind = "BINARY_1"
    basis = surface_series.XY
    limit = 230
    real_paraxial_step = True

    def row(self):
        row = super().row()
        if self.surface.params.get(9, 0.):
            row[surface_series.BASIS] = surface_series.ABSOLUTE_XY
        return row

    def links(self, field, param=0):
        if field == "param" and param == 9:
            raise ValueError("Binary 1 absolute coordinates is a discrete parameter")
        return super().links(field, param)

    def phase_power(self, wavelength_um):
        return 0.


class FringePhase(PhaseSurface, ZernikeFringeSag):
    kind = "FZERNPHA"
    basis = surface_series.FRINGE_PHASE
    unit = 2*np.pi
    centered_parameters = False

    def fill(self, row, params):
        Shape.fill(self, row, params)

    def row(self):
        row = super().row()
        row[surface_series.EXTRAPOLATE] = self.surface.params.get(1, 0.)
        return row

    def links(self, field, param=0):
        if field == "param" and param in (0, 1):
            raise NotImplementedError("diffraction order and extrapolation are discrete")
        return ExtendedAsphere.links(self, field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class StandardPhase(FringePhase):
    kind = "SZERNPHA"
    basis = surface_series.STANDARD_PHASE
    limit = 231


class AnnularPhase(StandardPhase):
    kind = "AZERNPHA"
    basis = surface_series.ANNULAR
    limit = 80

    def row(self):
        row = super().row()
        epsilon = self.surface.params.get(2, 0.)
        if not 0 <= epsilon < 1:
            raise ValueError("annular obscuration must be in [0, 1)")
        row[surface_series.OBSCURATION] = epsilon
        return np.concatenate((row, zernike_sag.annular_recurrence(epsilon)))

    def links(self, field, param=0):
        if field == "param" and param == 2:
            raise NotImplementedError("annular obscuration as a design variable")
        return super().links(field, param)


class RuledGrating(Implicit):
    diffractive = True
    mode = kernel.RULED
    real_exit_pupil = True
    order_param = 0
    default_order = 1.
    series_count = 13
    count_param = None
    max_terms = 240

    def count(self):
        if self.series_count is None:
            return self.param_count
        n = self.surface.params.get(self.series_count, 0)
        if not 0 <= n <= self.max_terms or n != int(n):
            raise ValueError(f"{self.kind}: grating term count must be an integer in [0, {self.max_terms}]")
        return 14 + int(n)

    def row(self):
        row = super().row()
        if self.series_count is not None and not row[surface_series.COEFF+13]:
            row[surface_series.COEFF+13] = 100.
        row[kernel.ORDER] = 2*np.pi*self.surface.params.get(self.order_param, self.default_order)
        row[kernel.NTERM] = 1
        return row

    def links(self, field, param=0):
        if field == "param" and param in (self.order_param, self.series_count):
            raise ValueError("grating order and term count are discrete")
        return super().links(field, param)

    def phase_power(self, wavelength_um):
        return 0.


def _integer_parameter(surface, par, default, low, high):
    n = surface.params.get(par, default)
    if not low <= n <= high or int(n) != n:
        raise ValueError(f"{surface.type}: par{par} must be an integer in [{low}, {high}]")
    return int(n)


class Binary3(Implicit):
    kind = "BINARY_3"
    basis = zoned.BINARY3
    mode = kernel.RULED
    diffractive = real_exit_pupil = True

    def count(self):
        return 13+4*_integer_parameter(self.surface, 13, 0, 0, 60)

    def row(self):
        row = super().row()
        p = row[surface_series.COEFF:]
        if not 0. < p[2] < p[3] or p[7] not in (0, 1):
            raise ValueError("Binary3 requires 0 < A1 < A2 and a binary break flag")
        row[kernel.ORDER], row[kernel.NTERM] = 2*np.pi, 1.
        return row

    def vertex_curvature(self, axis):
        return self.surface.curvature + (2*self.surface.params.get(14, 0.) if self.count() > 13 else 0.)

    def phase_power(self, wavelength_um):
        p = self.surface.params
        return -wavelength_um*.001*p.get(5, 1.)*p.get(15, 0.)/(np.pi*p[3]*p[3]) if self.count() > 13 else 0.

    def links(self, field, param=0):
        if field == "param" and param == 1 and not self.surface.params.get(1, 0.):
            raise ValueError("a zero radius denotes a plane and cannot be varied continuously")
        if field == "param" and param in (5, 6, 7, 8, 13):
            raise ValueError("Binary3 order, break, term count and phase offset readout are discrete or derived")
        return super().links(field, param)


class Binary4(Implicit):
    kind = "BINARY_4"
    basis = zoned.BINARY4
    mode = kernel.RULED
    diffractive = real_exit_pupil = True

    def counts(self):
        s = self.surface
        return _integer_parameter(s, 1, 4, 1, 60), _integer_parameter(s, 2, 2, 0, 20), _integer_parameter(s, 3, 2, 0, 20)

    def count(self):
        zones, na, np_ = self.counts()
        size = zones*(4+na+np_)
        if size > 242:
            raise ValueError("Binary4 supports up to 242 zone parameters")
        return 12+size

    def row(self):
        row = super().row()
        zones, na, np_ = self.counts()
        p = row[surface_series.COEFF:]
        p[:3] = zones, na, np_
        radii = p[12::4+na+np_]
        if radii[0] <= 0. or np.any(np.diff(radii) <= 0.):
            raise ValueError("Binary4 zone radii must be positive and strictly increasing")
        row[kernel.ORDER], row[kernel.NTERM] = 2*np.pi, 1.
        return row

    def vertex_curvature(self, axis):
        p = self.surface.params
        r = p.get(14, 0.)
        return (1./r if _val(r) else 0.) + (2*p.get(17, 0.)/(p[13]*p[13]) if self.counts()[1] else 0.)

    def phase_power(self, wavelength_um):
        p = self.surface.params
        _, na, np_ = self.counts()
        return -wavelength_um*.001*p.get(16, 0.)*p.get(17+na, 0.)/(np.pi*p[13]*p[13]) if np_ else 0.

    def links(self, field, param=0):
        _, na, np_ = self.counts()
        if field == "param" and param >= 14 and (param-14) % (4+na+np_) == 0 and not self.surface.params.get(param, 0.):
            raise ValueError("a zero radius denotes a plane and cannot be varied continuously")
        if field == "param" and (param <= 4 or (param >= 16 and (param-16) % (4+na+np_) == 0)):
            raise ValueError("Binary4 zone counts, orders and phase offset readout are discrete or derived")
        if field in ("curvature", "conic"):
            return []
        return super().links(field, param)


class ZonePlate(Implicit):
    real_paraxial_operand = True
    kind = "ZONEPLAT"
    basis = zoned.ZONEPLATE
    mode = kernel.ZONE_PLATE
    real_paraxial_step = real_exit_pupil = True
    media = None

    def count(self):
        return 13+_integer_parameter(self.surface, 13, 1, 0, 240)

    def sag(self, x, y):
        if self.media is None:
            raise ValueError("ZonePlate sag requires the incident and transmitted media from an OpticalSystem")
        return super().sag(x, y)

    def depth(self, wave):
        before, after, env, mirror = self.media
        n1 = float(before.index(wave, env)) if before is not None else 1.
        n2 = -n1 if mirror else float(after.index(wave, env))
        return .001*wave/(n2-n1) if n1 != n2 else 0.

    def row(self):
        row = super().row()
        p = row[surface_series.COEFF:]
        if p[0] not in (0., 1.) or p[1] <= 0. or p[2] <= 0.:
            raise ValueError("ZonePlate requires mode 0 or 1, positive radial spacing and reference wavelength")
        row[surface_series.RADIUS] = self.depth(p[2]) if self.media is not None else np.nan
        return row

    def vertex_curvature(self, axis):
        return 0.

    def links(self, field, param=0):
        if field == "param" and param in (1, 13):
            raise ValueError("ZonePlate mode and zone count are discrete")
        if field == "param" and param == 3:
            wave = self.surface.params[3]
            h = wave*1e-6
            return [(surface_series.RADIUS, (self.depth(wave+h)-self.depth(wave-h))/(2*h))]
        if field in ("curvature", "conic"):
            return []
        return super().links(field, param)


class RadialGrating(RuledGrating):
    kind = "RGRATING"
    basis = ruled_grating.RADIAL

    def vertex_curvature(self, axis):
        return self.surface.curvature + 2*self.surface.params.get(1, 0.)

    def links(self, field, param=0):
        if field == "param" and param == 9:
            raise ValueError("radial grating mode is discrete")
        return super().links(field, param)


class ToroidalGrating(RuledGrating):
    kind = "TOROGRAT"
    basis = ruled_grating.TOROIDAL
    order_param = 3
    default_order = 0.
    param_count = 3
    series_count = None

    def vertex_curvature(self, axis):
        if axis == "y":
            return self.surface.curvature
        rx = self.surface.params.get(1, 0.)
        return 1. / rx if _val(rx) else 0.


class EllipticalGrating(RuledGrating):
    kind = "ELLIGRAT"
    basis = grating.ELLIPTICAL1
    order_param = 2
    default_order = 0.
    real_paraxial_step = True
    paraxial_diffraction = False

    def vertex_curvature(self, axis):
        params = self.surface.params
        factor = params.get(3 if axis == "x" else 4, 0.)
        term = 17 if axis == "x" else 19
        radius = params.get(14, 100.)
        curvature = params.get(5, 0.) * factor * factor
        if params.get(13, 0.) >= term-14:
            curvature += 2*params.get(term, 0.)/(radius*radius)
        return curvature


class EllipticalGrating2(EllipticalGrating):
    kind = "ELLIGRA2"
    basis = grating.ELLIPTICAL2
    real_paraxial_step = False

    def vertex_curvature(self, axis):
        return 0.


class VariableLineGrating(RuledGrating):
    kind = "VARLSGRT"
    basis = grating.VARIABLE
    order_param = 1
    default_order = 0.
    series_count = None
    param_count = 5
    real_paraxial_step = True


class DiffractionGrating(PhaseSurface, ExtendedPolynomial):
    kind = "DGRATING"
    order_param = 2
    unit = 2000*np.pi
    real_exit_pupil = True

    def count(self):
        return 2

    def radius(self):
        return 1.

    def row(self):
        row = super().row()
        row[surface_series.COEFF:]= (0., self.surface.params.get(1, 0.))
        return row

    def links(self, field, param=0):
        if field == "param" and param == 1:
            return [(surface_series.COEFF+1, 1.)]
        if field == "param" and param != self.order_param:
            return []
        return PhaseSurface.links(self, field, param)

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Hologram1(PhaseSurface, ExtendedAsphere):
    kind = "HOLOGRM1"
    basis = surface_series.HOLOGRAM1
    first = 1
    count_param = radius_param = None
    order_param = 8
    real_paraxial_step = True
    real_exit_pupil = True

    def count(self):
        return 7

    def row(self):
        row = super().row()
        beams = row[surface_series.COEFF:]
        if self.surface.params.get(13, 0.) or beams[6] <= 0 or not np.any(beams[:3]) or not np.any(beams[3:6]):
            raise NotImplementedError("surface hologram needs two construction points and a positive construction wavelength")
        row[surface_series.OFFSET_X] = self.surface.curvature
        row[surface_series.OFFSET_Y] = self.surface.conic
        return row

    def links(self, field, param=0):
        links = super().links(field, param)
        if field in ("curvature", "conic"):
            links.append((surface_series.OFFSET_X if field == "curvature" else surface_series.OFFSET_Y, 1.))
        return links

    def vertex_curvature(self, axis):
        return self.surface.curvature


class Hologram2(Hologram1):
    kind = "HOLOGRM2"
    basis = surface_series.HOLOGRAM2


class ExtendedFresnel(Implicit):
    real_paraxial_operand = True
    kind = "XFRESNEL"
    basis = facets.EXTENDED
    mode = kernel.EXTRAPOLATED_INTERSECTION
    real_paraxial_step = real_exit_pupil = True
    opd_supported = False

    def count(self):
        return 15+_integer_parameter(self.surface, 13, 0, 0, 8)

    def vertex_curvature(self, axis):
        p = self.surface.params
        c = p.get(14, 0.) + (2*p.get(16, 0.) if self.count() > 15 else 0.)
        if self.basis == facets.CYLINDER:
            return 0. if axis == "x" else c
        return self.surface.curvature + 2*p.get(1, 0.) + c

    def links(self, field, param=0):
        if field == "param" and param == 13:
            raise ValueError("Fresnel term count is discrete")
        return super().links(field, param)


class CylinderFresnel(ExtendedFresnel):
    kind = "CFRESNEL"
    basis = facets.CYLINDER


class GeneralizedFresnel(ExtendedFresnel):
    kind = "GEN_FRES"
    basis = facets.GENERAL

    def count(self):
        return 14+_integer_parameter(self.surface, 13, 0, 0, 230)

    def row(self):
        row = super().row()
        if row[surface_series.COEFF+13] <= 0.:
            raise ValueError("GeneralizedFresnel requires a positive normalization radius")
        return row

    def vertex_curvature(self, axis):
        p = self.surface.params
        col = 17 if axis == "x" else 19
        r = p.get(14, 100.)
        return (2*p.get(col, 0.)/(r*r)) if self.count() >= col else 0.


class Fresnel(EvenAsphere):

    kind = "FRESNELS"
    verified = False
    opd_supported = False
    mode = kernel.PLANE

    def sag(self, x, y):
        _, zx, zy = super().sag(x, y)
        return np.zeros_like(zx), zx, zy


_SHAPES = {
    "STANDARD": Standard,
    "COORDBRK": Standard,
    "EVENASPH": EvenAsphere,
    **{cls.kind: cls for cls in (OddAsphere, AlternateEven, AlternateOdd, ExtendedAsphere, ExtendedOddAsphere, ExtendedPolynomial, QTypeAsphere, Tilted,
                                 Superconic, Irregular, Conjugate, OffAxisConic, QFreeform, Chebyshev, Polynomial, ZernikeFringeSag, ZernikeStandardSag, ZernikeAnnularSag)},
    "BICONICX": Biconic,
    **dict.fromkeys(grin.KINDS, Gradient),
    "BICONIC": Biconic,
    "BICONICZ": BiconicZernike,
    "TOROIDAL": Toroidal,
    "PARAXIAL": Paraxial,
    "RETROREF": RetroReflect,
    "ABCDSURF": RayMatrix,
    "PARAX_XY": ParaxialXY,
    **{cls.kind: cls for cls in (CubicSpline, ExtendedCubicSpline, Periodic, OddCosine, GridSag, GridPhase, ExtendedFresnel, CylinderFresnel, GeneralizedFresnel, Binary1, Binary2, Binary3, Binary4, ZonePlate, RadialGrating, ToroidalGrating, EllipticalGrating, EllipticalGrating2, VariableLineGrating, DiffractionGrating, FringePhase, StandardPhase, AnnularPhase, Hologram1, Hologram2)},
    "FRESNELS": Fresnel,
    "FRESNEL": Fresnel,
}


def make(surface: Surface, *, sag_normals=False) -> Shape:
    kind = surface.type.upper()
    cls = _SHAPES.get(kind)
    if cls is None:
        raise NotImplementedError(f"面型 {surface.type} 不在复现范围内")
    shape = cls(surface)
    shape.sag_normals = sag_normals
    return shape


_APERTURES = (0, 1, 2, 3, 4, 5, 6, 7, 10)


def aperture_row(item, aiming: bool) -> np.ndarray:
    s = item.surface
    code = s.aperture_code
    if code in (8, 9):
        raise NotImplementedError("用户定义面孔径（类型 8/9）需要外部孔径文件，未实现（两者的码值语义相反）")
    if code not in _APERTURES:
        raise NotImplementedError(f"孔径类型码 {code} 不在 1–10 范围内")
    epsilon = 1.0 - (1e-7 if item.is_stop and aiming else 1e-8)
    return np.array([code, s.ap_min, s.ap_max, s.ap_dx, s.ap_dy, (item.semi or s.ap_max) if code == 10 else 0.0, epsilon], dtype=float)


def alternate_start(surfaces):
    first = next((s.index for s in surfaces if s.type in ("ALTERNAT", "ALTERNAO")), None)
    if first is not None and (any(s.has_pose or s.mirror for s in surfaces)
                              or any(s.type != "STANDARD" or s.conic for s in surfaces if s.index > first)):
        raise NotImplementedError("Alternate surfaces require a coaxial transmitting lens followed by spherical or plane Standard surfaces")
    return first


def pack(system) -> kernel.Packed:
    items = system.items
    aiming = system.lens.ray_aiming > 0
    rows = [it.shape.row() for it in items]
    first = alternate_start(system.lens.surfaces)
    modes = [kernel.REVERSE_SPHERE if first is not None and it.index > first else it.shape.mode for it in items]
    if first is not None or kernel.POLYNOMIAL in modes or any(len(row) != kernel.ROW for row in rows):
        parameters = (np.concatenate(rows), np.cumsum([0, *(len(row) for row in rows)], dtype=np.int64))
    else:
        parameters = np.asarray(rows)
    profiles = None
    if any(it.type in grin.KINDS for it in items):
        profiles = np.zeros((len(items), grin.WIDTH))
        for i, it in enumerate(items):
            if it.type in grin.KINDS:
                profiles[i] = it.shape.profile
    return kernel.Packed(
        mode=np.array(modes, dtype=np.int64),
        P=parameters,
        AP=np.array([aperture_row(it, aiming) for it in items], dtype=np.float64),
        vz=np.array([it.vertex_z for it in items], dtype=np.float64),
        nafter=np.array([it.n_after for it in items], dtype=np.float64),
        mirror=np.array([bool(it.reflect) for it in items], dtype=np.bool_),
        sign=np.array([float(it.sign) for it in items], dtype=np.float64),
        index=np.array([it.index for it in items], dtype=np.int64),
        n0=float(system.n_before(0)),
        wavelength_mm=float(system.wavelength) * 1e-3,
        stop=-1 if system.stop is None else int(system.stop),
        poses=(np.array([inverse_pose(it.relative_pose)[:3] for it in items])
               if system.has_pose or profiles is not None else None),
        profiles=profiles,
        error_controlled=system.grin_integration == "error_controlled",
    )
