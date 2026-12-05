"""混合镜头中轴向矩形平板组的高斯定义光线传递。读取同一份原生文本以保留重复的 NSOD 行。"""

from __future__ import annotations

import math
import operator
from dataclasses import dataclass
from pathlib import Path

from .. import zmx
from ..material import MaterialSpec, material_spec, resolve
from ..system import OpticalSystem, paraxial_rays


@dataclass(frozen=True)
class Plate:
    front: float
    length: float
    exit_z: float
    widths: tuple[float, float, float, float]
    index: float
    material: MaterialSpec = None

    def exit_height(self, height, slope, axis):
        j = 0 if axis == "x" else 1
        entrance = height + self.front * slope
        denominator = self.index ** 2 + (self.index ** 2 - 1) * slope ** 2
        if denominator <= 0:
            raise ValueError("Gaussian defining ray totally reflected inside the NSC group")
        exit_height = entrance + self.length * slope / math.sqrt(denominator)
        if abs(entrance) >= self.widths[j] or abs(exit_height) >= self.widths[j + 2]:
            raise NotImplementedError("Gaussian defining ray outside the NSC plate faces")
        return exit_height + (self.exit_z - self.front - self.length) * slope


def _plate(surface, lines, system):
    records = {}
    for line in lines:
        fields = line.split()
        if fields and fields[0].startswith("NSO"):
            records.setdefault(fields[0], []).append(fields[1:])
    objects = records.get("NSOH", [])
    if len(objects) != 1 or objects[0][:3] != ["NSC_RBLK", "0", "0"]:
        raise NotImplementedError("Gaussian NSC propagation requires one rectangular volume per group")
    if surface.has_pose or surface.material or any(surface.params.get(i) for i in (1, 2, 4, 5, 6, 7, 8, 9)):
        raise NotImplementedError("Gaussian NSC propagation requires coaxial group ports in air")
    if len(records.get("NSOP", ())) != 1 or len(records["NSOP"][0]) != 7:
        raise ValueError("invalid NSC plate pose or material record")
    position = records["NSOP"][0]
    x, y, front, tx, ty, tz = map(float, position[:6])
    if x or y or tx or ty or tz:
        raise NotImplementedError("Gaussian NSC propagation requires a centred axial catalog-glass plate")
    parameters = records.get("NSOD", [])
    if any(len(row) < 2 for row in parameters):
        raise ValueError("invalid NSC object parameter")
    params = {int(row[0]): float(row[1]) for row in parameters}
    if not set(range(1, 6)) <= params.keys() or len(params) != len(parameters):
        raise ValueError("missing or duplicate NSC plate dimensions")
    dims = tuple(params[i] for i in (1, 2, 4, 5))
    length, exit_z = params[3], surface.params.get(3, 0.)
    if not (all(math.isfinite(v) and v > 0 for v in (*dims, length)) and
            math.isfinite(exit_z) and 0 <= front < front + length <= exit_z):
        raise ValueError("invalid NSC plate dimensions or axial extent")
    if any(v for k, v in params.items() if k > 5) or system.n_before(surface.index - 1) != 1.:
        raise NotImplementedError("Gaussian NSC propagation requires plane plate faces and air ports")
    spec = material_spec(position[6])
    medium = resolve(spec, system.glasses, system.lens.catalogs)
    if medium.reflect:
        raise NotImplementedError("reflecting NSC volume")
    return Plate(front, length, exit_z, dims, float(medium.index(system.wavelength, system.lens.environment)), spec)


def _native_system(path, wave, analysis="ParaxialGaussianBeam"):
    """解出指定波长的序列面及单独传递的平板组，保留原面号。"""
    text = zmx.decode_zmx_bytes(Path(path).read_bytes())
    lens = zmx.parse_text(text)
    if lens.raw.get("MODE", "MODE SEQ").split()[1] != "SEQ":
        raise NotImplementedError(f"{analysis} is unavailable in non-sequential mode")
    wave = operator.index(wave) or lens.primary_wave
    if not 1 <= wave <= len(lens.active_wavelengths):
        raise ValueError(f"{analysis} wavelength out of range")
    wavelength = lens.wavelengths[wave - 1][0]
    groups = {s.index: s for s in lens.surfaces if s.type == "NONSEQCO"}
    if not groups:
        return OpticalSystem(lens, wavelength), {}
    if lens.num_configs != 1:
        raise NotImplementedError("multi-configuration NSC group parameters")
    blocks = {i: [] for i in groups}
    current = None
    for line in text.splitlines():
        if line.startswith("SURF "):
            current = blocks.get(int(line.split()[1]))
        elif current is not None and line[:1].isspace():
            current.append(line)
    for s in groups.values():
        s.type = "STANDARD"
    system = OpticalSystem(lens, wavelength)
    plates = {i: _plate(s, blocks[i], system) for i, s in groups.items()}
    return system, plates


def _defining_ray(system, plates, height, slope, axis):
    """序列段走近轴传递，NSC 组内的两条定义光线各自按实光线折射。"""
    rows = []
    for stop, plate in plates.items():
        start = len(rows)
        rows.extend(paraxial_rays(system.items[start:stop], height, slope, system.n_before(start), axis))
        height, _, slope = rows[-1]
        height = plate.exit_height(height, slope, axis) + system.items[stop - 1].thickness * slope
    start = len(rows)
    rows.extend(paraxial_rays(system.items[start:], height, slope, system.n_before(start), axis))
    return rows
