"""同轴有焦系统的 Buchdahl–Rimmer 逐面像差，用 CODE V 2026 FORDER 交叉核对。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from ..system import OpticalSystem, paraxial_rays

TRANSVERSE = ("SA5", "TCO5", "OTSA", "OSSA", "ECOM", "TAS5", "SAG5", "PTB5", "DST5", "SA7")
WAVE = ("W060", "W151", "W240", "W242", "W331", "W333", "W420", "W422", "W511", "W080")


@dataclass
class HigherOrder:
    """按实际折射、反射面编号排列的横向像差（镜头单位）与波像差（波）；逐面相加得到系统值。"""

    surfaces: tuple[int, ...]
    transverse: dict[str, np.ndarray]
    waves: dict[str, np.ndarray]
    reconciled: bool = False


def _asphere(curvature, conic, deformation):
    """轴上矢高到八次项在基准球面上的三个微分系数。"""
    a4, a6, a8 = deformation
    c = curvature
    p = 8 * a4 + conic * c**3
    q = 12 * a6 + 0.75 * c**2 * (conic * (conic + 2) * c**3 - 2 * p)
    r = 16 * a8 + (5 * c**4 * (conic * (conic**2 + 3 * conic + 3) * c**3 - 3 * p) - 12 * c**2 * q - 6 * c * p**2) / 8
    return p, q, r


def _local(curvature, n, after, marginal, chief, invariant, departures):
    h, u, v = marginal
    y, t, z = chief
    c = curvature
    a, b = u + c * h, t + c * y
    ratio = n / after
    A, B = a * ratio, b * ratio
    dn = n - after
    g = n * (ratio - 1)
    sa, sb = g * h * (a + v), g * y * (b + z)
    petzval = c * (ratio - 1) * invariant**2 / n
    primary = np.array([sa*a*a, sa*a*b, sa*b*b, sb*a*b + invariant*(ratio-1)*b*(z+t), petzval,
                        sb*b*b, sb*a*b, sb*a*a, sa*a*b - invariant*(ratio-1)*a*(v+u)])
    w = (a*a + A*A + v*v - 3*u*u) / 8
    aa, ab, bb = 3*a*A + 2*v*v - 3*u*u, 3*a*B + 2*v*z - 3*u*t, 3*b*B + 2*z*z - 3*t*t
    da, dab, db = a*(3*u-v), b*(2*u-v)+a*t, b*(3*t-z)
    field = y*a*(b-t) + h*b*(z+t)
    slope = y*u*(b-t) - h*B*(z+t)
    swapped_field = h*b*(a-u) + y*a*(v+u)
    swapped_slope = h*t*(a-u) - y*A*(v+u)
    differential = np.array([3*w*sa*a,
                             sa*(b*aa + a*ab - z*da - v*dab)/4,
                             g*(field*aa + da*slope + h*(a+v)*(a*bb-v*db))/4,
                             sa*(b*ab-z*dab),
                             g*(field*ab + dab*slope + h*(a+v)*(b*bb-z*db))/4,
                             g*(field*bb + db*slope)/4])
    marginal_terms = a * differential
    chief_terms = b * differential
    reverse_dist = a * g * (swapped_field*aa + da*swapped_slope) / 4
    seventh = primary[0] * (10*w*w + sa*a*c*(2*v-5*u)/(8*n))
    if any(departures):
        p, q, r = departures
        p_jump, q_jump = dn*p, dn*q
        quartic = p_jump * np.array([h**4, h**3*y, h*h*y*y, h*y**3, y**4])
        primary += quartic[[0, 1, 2, 3, 0, 4, 3, 2, 1]] * [1, 1, 1, 1, 0, 1, 1, 1, 1]
        mm = ratio * invariant / after
        la, lb = (3*A-2*(1-2*ratio)*v)/4, (3*B-2*(1-2*ratio)*z)/4
        leading = la * quartic[[0, 1, 2, 2, 3, 4]] * [1, 2, 2, 4, 2, 1]
        leading += p_jump * mm * np.array([0, h**3/2, h*h*y, 2*h*h*y, 1.5*h*y*y, y**3])
        j, jbar = q_jump*h-c*p_jump*(3*A-5*v)/4, q_jump*y-c*p_jump*(3*B-5*z)/4
        alpha = (v*(v-a) + a*(3*A-v))/2
        beta = v*(z-b) + a*(3*B-z)
        gamma = (z*(z-b) + b*(3*B-z))/2
        lm, mu, nu = alpha*p_jump+j*h, beta*p_jump+2*j*y, h*gamma*p_jump+j*y*y
        higher = np.array([h**3*lm, h*h*y*lm+h**3*mu/2, h*y*y*lm+h*h*nu,
                           2*h*h*y*mu, h*y*y*mu/2+h*y*nu, y*y*nu])
        marginal_terms += a*leading + h*higher
        chief_terms += b*leading + y*higher
        reverse_dist += a*(quartic[0]*lb-p_jump*h**3*mm) + h**3*(alpha*p_jump*y+jbar*h*h)
        g1 = p*h*h
        g2 = h**3*(q*h+c*p*(a+3*u)/4)
        g3 = h**4*(r*h*h+c*q*h*(a+5*u)/3 + c*c*p*(a*a+4*a*u+5*u*u)/8 + p*p*h*a/4)
        angular = p*(g1*h*(1+2*ratio*(ratio-1)) + c*h*(4*c*h*(a+u)+A*(10*v+5*a+A))
                     +ratio*v*(3*a*a-10*u*u+A*(8*v+4*A+5*a)))/8
        seventh += a*dn*h**4*(q*h*h*(4*A+3*v*(2*ratio-1))/6+angular)
        seventh += h*(h*g3*dn + (g1*(differential[0]+leading[0]) + g2*sa*a)/2)
    m, f = marginal_terms, chief_terms
    fifth = np.array([m[0], f[0]+2*m[1], 2*f[1]+m[2]+m[3], m[2], f[2]+f[3]+2*m[4],
                      f[2], f[4]/2, m[5]-f[4]/2, f[5], reverse_dist])
    return primary, fifth, seventh


def _transfer(primary, local, fifth_before, fifth, invariant):
    """已累积的三阶像差改变后续面上的光线，五阶球差也会进入七阶。"""
    b, f, a, d, p, rb, rf, ra, rd = primary
    B, F, A, D, P, RB, RF, RA, RD = local
    spherical, coma = fifth[:2]
    mixed = (b*(P+4*A) + (5*f-4*rd)*F - (2*p+5*ra)*B)/2
    coma_correction = mixed + (b*(P+2*A) + 2*(2*f-rd)*F - (p+4*ra)*B)/2
    sagittal = (b*D + (2*f-rd)*(P+A) + (3*a-2*ra+p)*F - 3*rf*B)/2
    oblique = sagittal + b*D + (4*f-rd)*A - rf*B + (a-4*ra-2*p)*F
    oblique += 2*(f*(P+2*A) - rf*B + (a-2*ra)*F)
    elliptic = (3*f*D - (p+ra)*(P+A) + 2*(a-ra)*A + (d-2*rf)*F - rb*B)/2
    correction = np.array([1.5*(b*F-rd*B), coma_correction, oblique, sagittal,
                           elliptic + 3*f*D + (p-ra+3*a)*(P+3*A) - rb*B - (p+a)*A + (d-8*rf)*F,
                           elliptic, ((4*a+p)*D-rf*P+2*(d-2*rf)*A-2*rb*F)/4,
                           ((p-2*a)*D+(4*d-rf)*P-2*rb*F+2*(d+rf)*A)/4,
                           (3*d*D-rb*(P+3*A))/2, (b*(P+3*RA)-3*rd*RD)/2]) / invariant
    seventh = (0.5*b*b*(P+3*A)/invariant + 3*(fifth_before[0]-b*rd/invariant)*F
               + 3*(0.5*rd*rd/invariant-fifth_before[-1])*B + b*coma-5*rd*spherical)/(2*invariant)
    return correction, seventh


def higher_order_aberrations(system: OpticalSystem):
    """CODE V FORDER 的像空间五阶贡献与七阶球差。以最后一个视场的径向斜率、当前波长和近轴焦面为基准。"""
    surfaces = system.items[:-1]
    if not surfaces:
        raise ValueError("higher-order aberrations require at least one optical interface")
    afocal = system.lens.raw.get("FTYP", "").split()
    if len(afocal) > 7 and int(afocal[7]):
        raise NotImplementedError("afocal higher-order aberration scaling")
    if system.has_pose or any(it.type not in ("STANDARD", "EVENASPH") for it in surfaces):
        raise NotImplementedError("higher-order aberrations require centred conic or even-aspheric interfaces")
    if any(it.type == "EVENASPH" and it.surface.params.get(1, 0.) for it in surfaces):
        raise NotImplementedError("higher-order aberrations with quadratic aspheric departure")
    if system.finite_object or system.lens.field_type != "ANGLE":
        raise NotImplementedError("higher-order aberrations require an infinite object with angle fields")
    if not system.lens.fields:
        raise ValueError("higher-order aberrations require a field point")
    x, y, _ = system.lens.fields[-1]
    field = np.linalg.norm(np.tan(np.deg2rad([x, y])))
    if field == 0:
        raise ValueError("higher-order aberrations require a nonzero last field")
    pupil, radius = system.pupil_reference()
    if not np.isfinite(pupil):
        raise NotImplementedError("higher-order aberrations with a pupil at infinity")
    marginal = paraxial_rays(surfaces, radius, 0.)
    chief = paraxial_rays(surfaces, -pupil*field, field)
    invariant = radius * field
    image_na = -surfaces[-1].n_after * marginal[-1][2]
    if abs(image_na) < 1e-14:
        raise NotImplementedError("afocal higher-order aberration scaling")
    primary_before, fifth_before = np.zeros(9), np.zeros(10)
    transverse, waves = [], []
    length_um = {"MM": 1000., "CM": 10000., "IN": 25400., "M": 1e6}.get(system.lens.units)
    if length_um is None:
        raise NotImplementedError(f"higher-order aberration units {system.lens.units}")
    for k, (item, marginal_row, chief_row) in enumerate(zip(surfaces, marginal, chief)):
        c = item.surface.curvature
        deformation = [item.surface.params.get(i, 0.) if item.type == "EVENASPH" else 0. for i in (2, 3, 4)]
        departures = _asphere(c, item.surface.conic, deformation)
        primary, fifth, seventh = _local(c, system.n_before(k), item.n_after, marginal_row, chief_row, invariant, departures)
        transfer, seventh_transfer = _transfer(primary_before, primary, fifth_before, fifth, invariant)
        fifth += transfer
        primary_before += primary
        fifth_before += fifth
        b, f, oblique, sagittal, elliptic, elliptic1, astigmatism, petzval, distortion, _ = fifth
        seventh += seventh_transfer
        transverse.append([b, f, oblique, sagittal, elliptic, petzval+5*astigmatism, petzval+astigmatism, petzval, distortion, seventh])
        waves.append([b/6, f/5, sagittal/4, (oblique-sagittal)/4, elliptic1, elliptic/3-elliptic1,
                      (petzval+astigmatism)/2, 2*astigmatism, distortion, seventh/8])
    return HigherOrder(tuple(s.index for s in surfaces), dict(zip(TRANSVERSE, np.array(transverse).T/(2*image_na))),
                       dict(zip(WAVE, -np.array(waves).T*length_um/(2*system.wavelength))))
