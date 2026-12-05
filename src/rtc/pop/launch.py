"""由 POP 输入束参数生成首面之前的标量或 Jones 场。"""

import math
from dataclasses import replace

import numpy as np
from scipy.special import eval_genlaguerre, eval_hermite

from ..analysis.pop_fiber import PopField
from .beam import BeamPlane, Pilot
from .settings import PopSettings


def _pilot(waist, position, medium_wave):
    if not math.isfinite(waist) or waist <= 0:
        raise ValueError("beam waist must be finite and positive")
    return Pilot(position, math.pi * waist**2 / medium_wave, waist)


def _gaussian_inputs(kind, parameters, wavelength, medium_wave):
    if kind in ("GaussianWaist", "TopHat"):
        capacity = 8 if kind == "GaussianWaist" else 4
        if not 2 <= len(parameters) <= capacity:
            raise ValueError(f"{kind} requires two radii followed by optional source parameters")
        wx, wy, cx, cy, ax, ay, hx, hy = (*parameters, *([0.] * (8 - len(parameters))))
        pilots = tuple(_pilot(w, 0., medium_wave) for w in (wx, wy))
        if min(ax, ay, hx, hy) < 0 or not all(int(order) == order for order in (hx, hy)):
            raise ValueError("aperture radii and Hermite orders must be nonnegative, orders must be integers")
        orders = tuple(int(order) if order <= 30 else 0 for order in (hx, hy))
        return pilots, (cx, cy), (ax, ay), orders
    count = {"GaussianAngle": 4, "GaussianSizeAngle": 6, "AstigmaticGaussian": 6}.get(kind)
    if count is None:
        raise NotImplementedError(f"unsupported POP beam source: {kind}")
    if not count - 2 <= len(parameters) <= count:
        raise ValueError(f"incorrect number of {kind} parameters")
    params = (*parameters, *([0.] * (count - len(parameters))))
    if kind == "AstigmaticGaussian":
        pilots = tuple(_pilot(w, -z, medium_wave) for w, z in zip(params[:2], params[2:4], strict=True))
    else:
        angles = params[:2] if kind == "GaussianAngle" else params[2:4]
        if not all(0 < abs(angle) < 90 for angle in angles):
            raise ValueError("Gaussian divergence half-angle must be nonzero and below 90 degrees")
        pilots = []
        for size, angle in zip(params[:2], angles, strict=True):
            waist = wavelength / (math.pi * math.tan(math.radians(abs(angle))))
            pilot = _pilot(waist, 0., medium_wave)
            if kind == "GaussianSizeAngle":
                if size <= 0:
                    raise ValueError("incident Gaussian size must be positive")
                z = pilot.rayleigh * math.sqrt(max(0., (size / waist)**2 - 1))
                pilot = _pilot(waist, math.copysign(z, angle), medium_wave)
            pilots.append(pilot)
    return tuple(pilots), params[-2:], (0., 0.), (0, 0)


def _gaussian(kind, x, y, definition, spacing):
    pilots, (cx, cy), (ax, ay), orders = definition
    u, v = (x - cx) / pilots[0].size, (y - cy) / pilots[1].size
    radius2 = u**2 + v**2
    if kind == "TopHat":
        return (radius2 <= 1.).astype(float)
    amplitude = np.exp(-radius2)
    if ax and ay:
        rho2 = ((x - cx) / ax)**2 + ((y - cy) / ay)**2
        slope = 2.5 * max(ax / spacing[0], ay / spacing[1])
        amplitude *= np.clip(.5 + slope * (1. - rho2), 0., 1.)
    for order, coord in zip(orders, (u, v), strict=True):
        if order:
            amplitude *= eval_hermite(order, math.sqrt(2.) * coord)
    return amplitude


def _moment_pilots(amplitude, coords, wave):
    intensity = np.abs(amplitude)**2
    energy = intensity.sum()
    if energy <= 0:
        raise ValueError("the sampled source has zero power")
    pilots = []
    for axis, position in enumerate(coords):
        marginal = intensity.sum(axis=axis) / energy
        v = position.ravel()
        size = 2 * math.sqrt((v - v @ marginal)**2 @ marginal)
        pilots.append(_pilot(size, 0., wave))
    return tuple(pilots)


def _multimode(settings, coords, steps, wavelength, medium_wave):
    if not settings.multimode_lines or (settings.parameters and settings.parameters != (1., 1.)):
        raise NotImplementedError("multimode requires ZMM components with unit scale and a fixed seed")
    mode, phase = "COHERENT", 0.
    field = np.zeros((coords[1].size, coords[0].size), complex)
    for line in settings.multimode_lines:
        words = line.partition("!")[0].split()
        if not words:
            continue
        command, *values = words
        command = command.upper()
        if command in ("COHERENT", "INCOHERENT") and not values:
            mode = command
        elif command == "PHASE" and len(values) == 1:
            phase = math.radians(float(values[0]))
            if not math.isfinite(phase):
                raise ValueError("invalid ZMM component phase")
        elif command in ("GW", "TH") and len(values) >= 3:
            power, *params = map(float, values)
            if not all(math.isfinite(a) for a in (power, *params)) or power < 0:
                raise ValueError("invalid ZMM component weight or source parameters")
            kind = "GaussianWaist" if command == "GW" else "TopHat"
            definition = _gaussian_inputs(kind, params, wavelength, medium_wave)
            component = _gaussian(kind, *coords, definition, steps)
            norm = np.linalg.norm(component)
            if norm == 0:
                raise ValueError("a ZMM mode has zero power on the sampled grid")
            component *= math.sqrt(power) / norm
            if mode == "COHERENT":
                field += component * np.exp(1j * phase)
            else:
                field = np.hypot(abs(field), abs(component)).astype(complex)
        else:
            raise NotImplementedError(f"unsupported ZMM instruction: {line}")
    return field


def launch(settings: PopSettings, wavelength: float, index: float = 1.) -> BeamPlane:
    """以真空波长 mm 和入射折射率生成光束。返回首面相互作用之前的复场及导引束。"""
    if not all(math.isfinite(v) and v > 0 for v in (wavelength, index)):
        raise ValueError("wavelength and incident index must be finite and positive")
    medium_wave = wavelength / index
    kind = settings.source
    if kind == "File":
        from .zbf import read_beam
        if not settings.beam_file:
            raise ValueError("POP file source requires a ZBF path")
        beam, _ = read_beam(settings.beam_file, input_power=1., surface=settings.start)
        f = beam.field
        if not (math.isclose(f.wavelength_mm, medium_wave, rel_tol=1e-12)
                and math.isclose(beam.index, index, rel_tol=1e-12)):
            raise NotImplementedError("POP file launch at a different wavelength or medium")
        intensity = abs(f.ex)**2
        if f.ey is not None:
            intensity += abs(f.ey)**2
        power = intensity.sum()*f.dx*f.dy
        if power <= 0:
            raise ValueError("cannot launch an empty ZBF field")
        scale = 1.
        if settings.input_power is not None:
            scale = math.sqrt(settings.input_power/power)
        elif settings.peak_irradiance is not None:
            scale = math.sqrt(settings.peak_irradiance/intensity.max())
        return replace(beam, field=replace(f, ex=f.ex*scale, ey=None if f.ey is None else f.ey*scale,
                                          input_power=power*scale**2))
    parameters = settings.parameters or (settings.waist if kind == "GaussianWaist" else ())
    nx, ny = settings.sampling
    if kind in ("Laguerre", "Multimode"):
        width = settings.width or (50., 50.)
    else:
        definition = _gaussian_inputs(kind, parameters, wavelength, medium_wave)
        pilots = definition[0]
        width = settings.width or tuple(p.waist * max(1., abs(p.position) / p.rayleigh) * math.sqrt(math.pi*n)
                                        for p, n in zip(pilots, (nx, ny), strict=True))
    dx, dy = width[0] / nx, width[1] / ny
    x = (np.arange(nx) - nx//2) * dx
    y = (np.arange(ny)[:, None] - ny//2) * dy
    if kind == "Laguerre":
        if len(parameters) != 4:
            raise ValueError("Laguerre requires radial order, azimuthal order, waist and angle")
        n, l, waist, phi = parameters
        if min(n, l) < 0 or int(n) != n or int(l) != l:
            raise ValueError("Laguerre orders must be nonnegative integers")
        pilots = (_pilot(waist, 0., medium_wave),) * 2
        radial = 2 * (x*x + y*y) / waist**2
        amplitude = eval_genlaguerre(int(n), int(l), radial) * radial**(l/2) * np.exp(-radial/2)
        amplitude *= np.sin(l * np.arctan2(y, x) + math.radians(phi))
    elif kind == "Multimode":
        amplitude = _multimode(settings, (x, y), (dx, dy), wavelength, medium_wave)
        pilots = _moment_pilots(amplitude, (x, y), medium_wave)
    else:
        amplitude = _gaussian(kind, x, y, definition, (dx, dy))
        if any(definition[3]):
            pilots = _moment_pilots(amplitude, (x, y), medium_wave)
    references = pilots
    if not settings.separate_xy and pilots[0] != pilots[1]:
        if all(p.position == 0 for p in pilots):
            common = _pilot(math.sqrt(pilots[0].waist * pilots[1].waist), 0., medium_wave)
        else:
            common = min(pilots, key=lambda p: p.waist)
        references = (common, common)
    if kind == "Multimode" or (kind == "GaussianWaist" and any(definition[3])):
        center = amplitude[ny//2, nx//2]
        if center:
            amplitude = amplitude * (center.conjugate() / abs(center))
    if any(p.position for p in pilots):
        phase = sum(math.atan2(p.position, p.rayleigh) / 2 for p in references)
        for coordinate, center, pilot, ref in zip((x, y), definition[1], pilots, references, strict=True):
            curvature = pilot.position / (pilot.position**2 + pilot.rayleigh**2)
            phase = phase - math.pi / medium_wave * (coordinate - center)**2 * (curvature - 1/ref.reference_radius)
        amplitude = amplitude * np.exp(1j * phase)
    intensity = np.abs(amplitude)**2
    power = intensity.sum() * dx * dy
    if not np.isfinite(power) or power <= 0:
        raise ValueError("POP launch produced non-finite or zero sampled power")
    if settings.input_power is None:
        scale = math.sqrt((settings.peak_irradiance or 1.) / intensity.max())
    else:
        scale = math.sqrt(settings.input_power / power)
    ex, ey = amplitude * scale, None
    if settings.polarization:
        if settings.jones is None:
            raise ValueError("polarized beam launch requires a Jones vector")
        jx, jy = np.asarray(settings.jones) / np.linalg.norm(settings.jones)
        ex, ey = ex*jx, ex*jy
    radii = tuple(p.reference_radius for p in references)
    field = PopField(ex, dx, dy, x[0], y[0, 0], medium_wave, power * scale**2, ey, radii)
    return BeamPlane(settings.start, field, *references, index)
