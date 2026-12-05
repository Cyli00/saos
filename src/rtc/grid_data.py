"""顺序网格的 GDAT/GARR 和 ASCII DAT 交换格式。格点按先行后列、从左上开始排列。"""

from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np


_UNIT_MM = (1., 10., 25.4, 1000.)
_LENS_MM = {"MM": 1., "CM": 10., "IN": 25.4, "M": 1000.}


def dat_path(path, directory, default):
    path = Path(path)
    if path.is_absolute():
        return path
    if directory is not None:
        return Path(directory) / path
    if path.parent == Path("."):
        return Path.home() / "Documents" / "Zemax" / default / path
    return path


@contextmanager
def dat_output(path):
    path = Path(path)
    output = NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            yield output
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@dataclass(eq=False)
class GridData:
    """数值以镜头单位或相位弧度计；每行依次存值、两向导数、混合导数和无效标志。"""

    nx: int
    ny: int
    dx: float
    dy: float
    xdec: float
    ydec: float
    nodes: np.ndarray
    native_tail: tuple = ()
    _original: tuple[str, ...] = field(default=(), init=False, repr=False)
    _original_state: tuple = field(default=(), init=False, repr=False)

    def _state(self):
        return (self.nx, self.ny, self.dx, self.dy, self.xdec, self.ydec, self.native_tail,
                sha256(np.ascontiguousarray(self.nodes)).digest())

    @classmethod
    def from_native(cls, records):
        header = records[0].split()
        if header[0] != "GDAT" or any(line.split(maxsplit=1)[0] != "GARR" for line in records[1:]):
            raise ValueError("expected one GDAT header followed by GARR nodes")
        grid = cls.from_records(header[1:], [line.split()[1:] for line in records[1:]])
        grid._original = tuple(records)
        grid._original_state = grid._state()
        return grid

    @classmethod
    def from_records(cls, header, records):
        if len(header) < 6:
            raise ValueError("incomplete grid header")
        nx, ny = (int(s) for s in header[:2])
        dx, dy, xdec, ydec = map(float, header[2:6])
        if nx < 2 or ny < 2 or dx <= 0 or dy <= 0 or not np.all(np.isfinite([dx, dy, xdec, ydec])):
            raise ValueError("invalid grid dimensions, spacing or offset")
        if len(records) != nx * ny:
            raise ValueError(f"expected {nx * ny} grid nodes, got {len(records)}")
        nodes = np.full((ny, nx, 5), np.nan)
        flat = nodes.reshape(-1, 5)
        for parts in records:
            if len(parts) not in (5, 6):
                raise ValueError("expected four grid values and an optional invalid flag")
            index = int(parts[0])
            if not 0 <= index < len(flat) or not np.isnan(flat[index, 0]):
                raise ValueError(f"invalid or repeated grid node {index}")
            flat[index, :4] = parts[1:5]
            flat[index, 4] = float(parts[5]) if len(parts) == 6 else 0.
        if not np.isfinite(nodes).all() or not np.isin(nodes[:, :, 4], [0., 1.]).all():
            raise ValueError("invalid grid node values")
        return cls(nx, ny, dx, dy, xdec, ydec, nodes, tuple(header[6:]))

    def records(self, *, phase=False):
        if self._original and self._state() == self._original_state:
            yield from self._original
            return
        yield "GDAT " + " ".join(map(str, (self.nx, self.ny, self.dx, self.dy, self.xdec, self.ydec,
                                            *(self.native_tail or (() if phase else ("0", "0", "0", "1"))))))
        for i, (z, zx, zy, zxy, invalid) in enumerate(self.nodes.reshape(-1, 5)):
            yield f"GARR {i} {z:.17g} {zx:.17g} {zy:.17g} {zxy:.17g} {int(invalid)}"

    @classmethod
    def read_dat(cls, path, *, lens_units="MM", phase=False, grid_directory=None):
        """导入一次 DAT。文件选择器中的相对文件名由 Grid Files 目录解析。"""
        path = dat_path(path, grid_directory, Path("Objects") / "Grid Files")
        with path.open(encoding="ascii") as source:
            lines = (s.strip() for s in source if s.strip() and not s.lstrip().startswith("!"))
            header = next(lines, "").split()
            if len(header) != 7 or header[4] not in ("0", "1", "2", "3") or lens_units not in _LENS_MM:
                raise ValueError("invalid DAT header or lens unit")
            if min(int(header[0]), int(header[1])) < 5:
                raise ValueError("grid DAT requires at least five nodes on each axis")
            scale = _UNIT_MM[int(header[4])] / _LENS_MM[lens_units]
            dx, dy = (abs(float(v)) * scale for v in header[2:4])
            grid = cls.from_records([*header[:2], dx, dy, *(float(v) * scale for v in header[5:])],
                                    [[i, *s.split()] for i, s in enumerate(lines)])
        dx_units = 1. if phase else scale
        grid.nodes[:, :, :4] *= (dx_units, dx_units / scale, dx_units / scale, dx_units / scale**2)
        grid.nodes[:, :, 4] = 0.
        if not grid.nodes[:, :, 1:4].any():
            z = grid.nodes[:, :, 0]
            zy, zx = np.gradient(z, -dy, dx)
            grid.nodes[:, :, 1:4] = np.stack((zx, zy, np.gradient(zx, -dy, axis=0)), axis=-1)
        return grid

    def write_dat(self, path, *, lens_units="MM", unitflag=0, phase=False):
        """按指定长度单位导出 DAT，目标文件原子替换。"""
        if unitflag not in range(4) or lens_units not in _LENS_MM:
            raise ValueError("invalid DAT output units")
        path = Path(path)
        scale = _LENS_MM[lens_units] / _UNIT_MM[unitflag]
        amp = 1. if phase else scale
        with dat_output(path) as out:
            out.write(f"{self.nx} {self.ny} {self.dx*scale:.17g} {self.dy*scale:.17g} {unitflag} "
                      f"{self.xdec*scale:.17g} {self.ydec*scale:.17g}\n")
            for z, zx, zy, mixed, invalid in self.nodes.reshape(-1, 5):
                out.write(f"{amp*z:.17g} {amp*zx/scale:.17g} {amp*zy/scale:.17g} "
                          f"{amp*mixed/scale**2:.17g} {int(invalid)}\n")
