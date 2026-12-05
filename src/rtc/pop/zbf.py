"""OpticStudio ZBF v1。复采样模方在文件内为 W，在内存中为 W/mm²。"""

import math
import os
import struct
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from ..analysis.pop_fiber import _read_zbf
from .beam import BeamPlane, Pilot


def read_beam(path, *, input_power, surface=0):
    """同时读取采样复场、两个导引束、介质折射率和文件记录的接收效率、系统效率。"""
    field, values, scale = _read_zbf(path, input_power)
    x = Pilot(*(v * scale for v in values[11:14]))
    y = Pilot(*(v * scale for v in values[14:17]))
    return BeamPlane(surface, field, x, y, values[18]), values[19:21]


def write_zbf(path, beam, *, receiver_efficiency=0., system_efficiency=0., units="mm", text=False):
    """原子写入二进制或 ASCII 格式的有偏振或标量 ZBF；长度单位可选 mm、cm、in、m。"""
    codes = {"mm": (0, 1.), "cm": (1, 10.), "in": (2, 25.4), "m": (3, 1000.)}
    if units not in codes or not all(math.isfinite(v) and 0 <= v <= 1 for v in (receiver_efficiency, system_efficiency)):
        raise ValueError("invalid ZBF units or efficiencies")
    field = beam.field
    ny, nx = field.ex.shape
    if not all(32 <= n <= 16384 and n & (n-1) == 0 for n in (nx, ny)):
        raise ValueError("ZBF dimensions must be powers of two from 32 to 16384")
    if (field.x_min, field.y_min) != (-nx//2 * field.dx, -ny//2 * field.dy):
        raise ValueError("ZBF requires a grid centered on the chief ray")
    if field.reference_radii != (beam.pilot_x.reference_radius, beam.pilot_y.reference_radius):
        raise ValueError("ZBF pilot and sampled field have different phase references")
    code, scale = codes[units]
    x, y = beam.pilot_x, beam.pilot_y
    lengths = (field.dx, field.dy, x.position, x.rayleigh, x.waist, y.position, y.rayleigh, y.waist, field.wavelength_mm)
    header = (1, nx, ny, int(field.ey is not None), code, 0, beam.surface, 0, 0,
              *(v / scale for v in lengths), beam.index, receiver_efficiency, system_efficiency, *([0.] * 8))
    path = Path(path)
    temporary = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temporary:
            if text:
                temporary.write(("A\n" + "\n".join(format(v, ".17g") for v in header) + "\n").encode("ascii"))
            else:
                temporary.write(struct.pack("<9i20d", *header))
            for component in (field.ex, field.ey):
                if component is not None:
                    samples = np.asarray(component * math.sqrt(field.dx * field.dy), dtype="<c16")
                    if text:
                        np.savetxt(temporary, samples.ravel().view("<f8"), fmt="%.17g")
                    else:
                        samples.tofile(temporary)
        os.replace(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)
