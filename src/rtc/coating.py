"""OpticStudio 膜系文件、缩放薄膜特征矩阵和功率归一化的 s/p 场系数。波长、物理膜厚用 µm，角度用度。"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from math import isqrt
import os
from pathlib import Path

import numpy as np

from .textio import decode_text


@dataclass(frozen=True)
class Coefficients:
    """以界面切向一致的方向报告反射相位，模平方直接给出能流比。"""

    rs: np.ndarray
    rp: np.ndarray
    ts: np.ndarray
    tp: np.ndarray

    transmission_phase: tuple | None = None

    def curves(self):
        """镀膜分析的强度、场相位、二向衰减及延迟；角度用度。"""
        rs, rp, ts, tp, a_s, a_p = self.intensities()
        ps, pp = self.transmission_phase if self.transmission_phase is not None else np.angle((self.ts, self.tp))
        pts, ptp = np.rad2deg(ps), np.rad2deg(pp)
        prs, prp = np.angle((self.rs, self.rp), deg=True)

        def diattenuation(s, p):
            return np.abs(s - p) / np.where(s + p == 0., 1., s + p)

        return {"S-Reflect": rs, "P-Reflect": rp, "S-Transmit": ts, "P-Transmit": tp, "S-Absorb": a_s, "P-Absorb": a_p,
                "S-Phase-T": pts, "P-Phase-T": ptp, "S-Phase-R": prs, "P-Phase-R": prp,
                "Diatt-T": diattenuation(ts, tp), "Diatt-R": diattenuation(rs, rp),
                "Retard-T": (ptp - pts + 180) % 360 - 180, "Retard-R": (prp - prs) % 360 - 180}

    def intensities(self):
        """按 Rs、Rp、Ts、Tp、As、Ap 排列。"""
        rs, rp, ts, tp = (np.abs(a) ** 2 for a in (self.rs, self.rp, self.ts, self.tp))
        return rs, rp, ts, tp, 1 - rs - ts, 1 - rp - tp


@dataclass
class Taper:
    dx: float = 0
    dy: float = 0
    angle: float = 0
    terms: dict = field(default_factory=dict)

    def factor(self, x, y, curvature):
        a = np.deg2rad(self.angle)
        x, y = np.asarray(x) - self.dx, np.asarray(y) - self.dy
        u, v = x * np.cos(a) - y * np.sin(a), x * np.sin(a) + y * np.cos(a)
        r = np.hypot(u, v)
        value = 0.
        for (kind, i), c in self.terms.items():
            if kind == "RT":
                value += c * r ** i
            elif kind == "CT":
                value += c * np.maximum(0., 1 - (r * curvature) ** 2) ** (0.5 * i)
            else:
                degree = (isqrt(8 * i + 1) - 1) // 2
                j = i - degree * (degree + 1) // 2
                value += c * u ** (degree - j) * v ** j
        return np.maximum(value, 0.)


@dataclass(frozen=True)
class Layer:
    material: str
    thickness: float
    absolute: bool
    taper: str
    number: int
    closes_repeat: bool = False


@dataclass
class Table:
    angles: np.ndarray
    waves: np.ndarray
    values: np.ndarray

    def sample(self, cosine, wave):
        spectrum = [np.array([np.interp(wave, self.waves, column) for column in rows.T]) for rows in self.values]
        knots = np.cos(np.deg2rad(self.angles[::-1]))
        return np.array([np.interp(cosine, knots, column[::-1]) for column in np.array(spectrum).T])


@dataclass(frozen=True)
class Ideal:
    amplitudes: tuple
    no_pi: bool
    tir: float


def _numbers(words, low, high):
    if not low <= len(words) <= high:
        raise ValueError(f"expected {low}–{high} numbers: {words}")
    values = tuple(map(float, words))
    if not np.isfinite(values).all():
        raise ValueError(f"non-finite coating data: {words}")
    return values


def _ideal(kind, args):
    if kind == "IDEAL2":
        v = _numbers(args, 8, 10)
        sr, st, pr, pt = (complex(*v[i:i+2]) for i in range(0, 8, 2))
        if len(v) == 10 and v[9] < 0:
            raise ValueError("negative ideal coating TIR intensity")
        return Ideal((sr, pr, st, pt), bool(v[8]) if len(v) >= 9 else False, v[9] if len(v) == 10 else 1.)
    v = _numbers(args, 2, 3)
    if min(v) < 0:
        raise ValueError("negative ideal coating intensity")
    t, r = np.sqrt(np.array(v[:2]) / max(1., sum(v[:2])))
    return Ideal((-r, -r, t, t), False, v[2] if len(v) == 3 else 1.)


def _layers(rows, materials, tapers):
    layers, start, repeat = [], 0, 0
    for number, (material, *args) in enumerate(rows, 1):
        if material not in materials or not 1 <= len(args) <= 4:
            raise ValueError(f"invalid coating layer {material} {args}")
        d, = _numbers(args[:1], 1, 1)
        absolute = len(args) > 1 and int(args[1]) != 0
        count = int(args[2]) if len(args) >= 3 else 0
        taper = args[3] if len(args) == 4 else ""
        if d < 0 or count < 0 or (taper and taper not in tapers):
            raise ValueError(f"invalid layer thickness, repeat or taper {args}")
        layers.append(Layer(material, d, absolute, taper, number, repeat > 0 and count == repeat))
        if count > 1:
            if repeat == 0:
                start, repeat = len(layers) - 1, count
            elif repeat == count:
                if (len(layers) - start) * count + start > 100000:
                    raise NotImplementedError("expanded coating exceeds 100000 layers")
                layers.extend(layers[start:] * (repeat - 1))
                repeat = 0
            else:
                raise ValueError("mismatched coating repeat counts")
    if repeat:
        raise ValueError("unterminated coating repeat group")
    return tuple(layers)


def _table(rows):
    angles, grids = [], []
    for key, *args in rows:
        if key == "ANGL":
            angles.extend(_numbers(args, 1, 1))
            grids.append([])
        elif key == "WAVE" and grids:
            values = _numbers(args, 5, 9)
            if min(values[1:5]) < 0:
                raise ValueError("negative TABLE intensity")
            grids[-1].append((*values, *((0.,) * (9 - len(values)))))
        else:
            raise ValueError(f"invalid TABLE row {key}")
    grid = np.asarray(grids)
    if not grids or grid.ndim != 3 or not grid.shape[1] or np.any(np.diff(angles) <= 0) or min(angles) < 0 or max(angles) > 90:
        raise ValueError("invalid TABLE angle grid")
    waves = grid[0, :, 0]
    if waves[0] <= 0 or np.any(np.diff(waves) <= 0) or np.any(grid[:, :, 0] != waves):
        raise ValueError("invalid TABLE wavelength grid")
    return Table(np.array(angles), waves, grid[:, :, 1:].astype(np.float32).astype(float))


@dataclass
class CoatingFile:
    materials: dict = field(default_factory=dict)
    tapers: dict = field(default_factory=dict)
    coatings: dict = field(default_factory=dict)

    @classmethod
    def read(cls, path):
        return cls.parse(decode_text(Path(path).read_bytes()))

    @classmethod
    def parse(cls, text):
        catalog = cls()
        sections = []
        for line in text.splitlines():
            words = line.partition("!")[0].upper().split()
            if not words:
                continue
            if words[0] in ("MATE", "COAT", "TAPR", "IDEAL", "IDEAL2", "TABLE", "ENCRYPTED"):
                if len(words) < 2:
                    raise ValueError(f"missing coating section name: {line}")
                sections.append((words, []))
            elif sections:
                sections[-1][1].append(words)
            else:
                raise ValueError(f"expected coating section: {line}")
        for (kind, name, *args), rows in sections:
            if kind == "MATE":
                grid = np.array([_numbers(row, 2, 3) + ((0.,) if len(row) == 2 else ()) for row in rows])
                if len(grid) > 120:
                    grid = grid[[*range(119), -1]]
                if not grid.size or np.any(np.diff(grid[:, 0]) <= 0):
                    raise ValueError(f"{name}: invalid dispersion grid")
                catalog.materials[name] = grid
            elif kind == "TAPR":
                taper = Taper()
                for key, *args in rows:
                    if key in ("DX", "DY", "AN"):
                        value, = _numbers(args, 1, 1)
                        setattr(taper, {"DX": "dx", "DY": "dy", "AN": "angle"}[key], value)
                    else:
                        index, value = _numbers(args, 2, 2)
                        if index != int(index) or not 0 <= index <= {"RT": 22, "CT": 5, "PT": 20}.get(key, -1):
                            raise ValueError(f"{name}: invalid taper term {key} {index}")
                        taper.terms[key, int(index)] = value
                catalog.tapers[name] = taper
            elif kind == "COAT":
                if name.startswith("I.") and not rows:
                    t = float(name[1:])
                    catalog.coatings[name] = _ideal("IDEAL", [t, 1. - t])
                else:
                    catalog.coatings[name] = _layers(rows, catalog.materials, catalog.tapers)
            elif kind == "TABLE":
                catalog.coatings[name] = _table(rows)
            elif kind == "ENCRYPTED":
                catalog.coatings[name] = None
            else:
                catalog.coatings[name] = _ideal(kind, args)
        return catalog

    def index(self, material, wavelength):
        grid = self.materials[material.upper()]
        return np.interp(wavelength, grid[:, 0], grid[:, 1] + 1j * grid[:, 2])

    def coefficients(self, name, wavelength, primary, n_in, n_out, angle_deg, *, mirror=False, reverse=False,
                     x=0., y=0., curvature=0., ray_phase=False, modifiers=None):
        """给定入射角求场系数。玻璃出空气时 reverse=True；镜面最后一层作半无限基底。"""
        a = np.asarray(angle_deg, dtype=float)
        if not np.all(np.isfinite(a) & (a >= 0) & (a <= 90)) or not all(np.isfinite(v) and v > 0 for v in (wavelength, primary, n_in, n_out)):
            raise ValueError("invalid wavelength, incident angle or refractive index")
        cosine = np.cos(np.deg2rad(a))
        tangential = n_in * np.sin(np.deg2rad(a))
        name = name.upper()
        if name and name not in self.coatings:
            raise NotImplementedError(f"unknown coating {name}")
        coating = self.coatings[name] if name else ()
        if coating is None:
            raise NotImplementedError(f"encrypted coating {name}")
        if isinstance(coating, (Ideal, Table)):
            reverse_phase = not mirror and n_in > n_out
            tir = (tangential > n_out) & (not mirror)
            if isinstance(coating, Ideal):
                rs, rp, ts, tp = coating.amplitudes
                reverse_phase &= not coating.no_pi
                tir_r = np.sqrt(coating.tir)
            else:
                table_cos = np.sqrt(np.maximum(0., 1 - (tangential / n_out) ** 2)) if reverse_phase else cosine
                values = coating.sample(table_cos, wavelength)
                rs, rp, ts, tp = np.sqrt(values[:4]) * np.exp(1j * np.deg2rad(values[4:]))
                tir_r = 1.
            sign = -1 if reverse_phase else 1
            return Coefficients(np.where(tir, tir_r, sign * rs), np.where(tir, tir_r, sign * rp),
                                np.where(tir, 0., ts), np.where(tir, 0., tp))

        layers = list(reversed(coating)) if reverse and not mirror else list(coating)

        indices = [n_in]
        distances = []
        for layer in layers:
            multiplier, dn, dk = (modifiers or {}).get(layer.number, (1., 0., 0.))
            index = self.index(layer.material, wavelength) + complex(dn, dk)
            indices.append(index)
            d = layer.thickness * multiplier
            if not layer.absolute:
                # 主波长的相对厚度用偏置后的折射率，其他波长取主波长表值。
                reference = index.real if wavelength == primary else self.index(layer.material, primary).real
                d *= primary / reference
            if layer.taper:
                d = d * self.tapers[layer.taper].factor(x, y, curvature)
            distances.append(d)
        if mirror and layers:
            substrate = indices[-1]
        else:
            substrate = 0.7 - 7j if mirror else n_out
        indices.append(substrate)
        optical_distances = distances
        if mirror and layers and not layers[-1].closes_repeat:
            optical_distances = [*distances[:-1], 0.]
        coefficients = _stack(indices, optical_distances, wavelength, tangential, cosine)
        if not ray_phase or not layers:
            return coefficients
        total = sum(optical_distances)
        kz_ref = np.sqrt(np.maximum(0., n_out ** 2 - tangential ** 2)) if reverse else n_in * cosine
        bulk_index = n_out if reverse else n_in
        if np.all(tangential == 0.):
            delay = total * bulk_index
        else:
            if np.any(kz_ref == 0.):
                raise NotImplementedError("ray-equivalent transmission phase at total internal reflection")
            delay = total * bulk_index ** 2 / kz_ref
            for index, d in zip(indices[1:], optical_distances):
                axial = np.sqrt(np.maximum(0., index.real ** 2 - tangential ** 2))
                # 倏逝膜计入几何厚度，真机相位换算中它的横向位移为零。
                shift = np.divide(tangential ** 2, axial, out=np.zeros_like(axial), where=axial > 0.)
                delay -= d * shift
        phase = np.exp(2j * np.pi * delay / wavelength)
        reflected = np.exp(4j * np.pi * total * kz_ref / wavelength)
        return Coefficients(coefficients.rs * reflected, coefficients.rp * reflected, coefficients.ts * phase, coefficients.tp * phase)


def _stack(indices, distances, wavelength, tangential, cos_in):
    kz = [indices[0] * cos_in if n == indices[0] else np.sqrt(n ** 2 - tangential ** 2 + 0j) for n in indices]
    kz = [np.where((v.real == 0) & (v.imag > 0), -v, v) for v in kz]
    results = []
    for p in (False, True):
        admittance = [k / n ** 2 if p else k for k, n in zip(kz, indices)]
        field, flux_field, scale = 1., admittance[-1], 1.
        for i in reversed(range(1, len(indices) - 1)):
            length = 2 * np.pi * distances[i - 1] / wavelength
            exponent = -1j * length * kz[i]
            multiplier = np.exp(exponent)
            # 特征矩阵乘以单程传播因子，吸收厚层不溢出；临界角用 sin(δ)/导纳的解析极限。
            sine = -0.5 * np.expm1(2 * exponent)
            cosine = 1. - sine
            y = admittance[i]
            limit = 1j * length * (indices[i] ** 2 if p else 1.)
            ratio = np.where(y == 0., limit, sine / np.where(y == 0., 1., y))
            field, flux_field = cosine * field + ratio * flux_field, sine * y * field + cosine * flux_field
            rescale = np.maximum(abs(field), abs(flux_field))
            rescale = np.where(rescale > 1e100, rescale, 1.)
            field, flux_field, scale = field / rescale, flux_field / rescale, scale * multiplier / rescale
        incident = admittance[0] * field
        denominator = incident + flux_field
        reflection = (incident - flux_field) / denominator
        transmission = 2 * admittance[0] * scale / denominator
        flux = kz[-1].real
        if p:
            reflection = -reflection
            cos_out = kz[-1] / indices[-1]
            transmission = transmission * (indices[0] / indices[-1]) * np.exp(1j * np.angle(cos_out))
            flux = (indices[-1].conjugate() * cos_out).real
        results.append((reflection, transmission * np.sqrt(np.maximum(0., flux) / (indices[0] * cos_in)), np.angle(transmission)))
    (rs, ts, ps), (rp, tp, pp) = results
    return Coefficients(rs, rp, ts, tp, (ps, pp))


@lru_cache(maxsize=8)
def _cached_catalog(path, mtime_ns, size):
    return CoatingFile.read(path)


def lens_catalog(lens):
    """按镜头 COFN 查找镀膜文件，可用 RTC_COATINGS 指定目录。"""
    if not any(s.coating for s in lens.surfaces):
        return CoatingFile()
    name = lens.coating_file
    if not name or Path(name).name != name or "/" in name or "\\" in name:
        raise ValueError("expected coating catalog filename")
    path = Path(os.environ.get("RTC_COATINGS", Path.home() / "Documents" / "Zemax" / "Coatings")) / name
    try:
        stat = path.stat()
    except FileNotFoundError as exc:
        raise NotImplementedError(f"coating catalog unavailable: {path}") from exc
    return _cached_catalog(path, stat.st_mtime_ns, stat.st_size)
