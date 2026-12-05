"""ZTG 表玻璃的光谱、自然样条及表边端点。"""

from dataclasses import dataclass
from pathlib import PureWindowsPath

import numpy as np
from scipy.interpolate import CubicSpline

from ..textio import decode_text
from .types import MaterialInvalid, MaterialUnsupported


@dataclass(frozen=True)
class Table:
    name: str
    density: float
    waves: np.ndarray
    samples: np.ndarray
    spline: CubicSpline | None

    def at(self, waves):
        if self.spline is None:
            return np.broadcast_to(self.samples[0], np.shape(waves)+(2,))
        return self.spline(np.clip(waves, self.waves[0], self.waves[-1]))

    def index(self, waves):
        return self.at(waves)[..., 0]

    def transmission(self, wave, distance):
        return np.exp(-self.at(wave)[..., 1] * distance)


def read_table(folder, name):
    if PureWindowsPath(name).name != name or not name.upper().endswith(".ZTG"):
        raise MaterialInvalid(f"invalid ZTG catalog filename: {name}")
    path = folder / name
    if not path.is_file() and folder.is_dir():
        path = next((f for f in folder.iterdir() if f.name.upper() == name.upper()), path)
    if not path.is_file():
        raise MaterialUnsupported(f"{name}: table glass missing from {folder}")
    if path.stat().st_size > 2**20:
        raise MaterialInvalid(f"{name}: oversized ZTG file")
    density = 0.
    rows = []
    for line in decode_text(path.read_bytes()).splitlines():
        fields = line.split("!", 1)[0].split()
        if not fields:
            continue
        try:
            if fields[0].upper() == "DENSITY" and len(fields) == 2:
                density = float(fields[1])
                if not np.isfinite(density) or density < 0.:
                    raise ValueError
                continue
            values = list(map(float, fields))
            if len(values) not in (2, 4) or not np.all(np.isfinite(values)) or min(values[:2]) <= 0.:
                raise ValueError
            if rows and values[0] <= rows[-1][0]:
                raise ValueError
            trans, thick = values[2:] or (1., 1.)
            if not 0. < trans <= 1. or thick <= 0.:
                raise ValueError
        except ValueError as exc:
            raise MaterialInvalid(f"{name}: invalid table row {line!r}") from exc
        rows.append((values[0], values[1], -np.log(trans)/thick))
    if not 1 <= len(rows) <= 1200:
        raise MaterialInvalid(f"{name}: expected 1–1200 ZTG samples")
    data = np.array(rows)
    w, samples = data[:, 0], data[:, 1:]
    if 1 < len(w) < 5:
        w = np.r_[w[0]*.98, w[0]*.99, w, w[-1]*1.01, w[-1]*1.02]
        samples = np.pad(samples, ((2, 2), (0, 0)), mode="edge")
    spline = CubicSpline(w, samples, bc_type="natural") if len(w) > 1 else None
    return Table(name, density, w, samples, spline)
