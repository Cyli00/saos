"""从等间距 POP 终面复场计算单模光纤重叠。场、相位参考和发射功率均由调用方提供。"""

from __future__ import annotations

import math
import operator
import os
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class PopField:
    """POP 面上复振幅按 [y,x] 排列，模方为辐照度。原点为首个采样点，步长、介质波长和参考半径用 mm。

    两轴参考半径取有符号值，平面用无穷大。发射功率与输出辐照度积分须用同一功率单位。
    """

    ex: np.ndarray
    dx: float
    dy: float
    x_min: float
    y_min: float
    wavelength_mm: float
    input_power: float
    ey: np.ndarray | None = None
    reference_radii: tuple[float, float] = (math.inf, math.inf)

    def __post_init__(self):
        if not all(math.isfinite(v) and v > 0 for v in (self.dx, self.dy, self.wavelength_mm, self.input_power)):
            raise ValueError("POP spacing, medium wavelength and input power must be finite and positive")
        if not math.isfinite(self.x_min) or not math.isfinite(self.y_min):
            raise ValueError("POP grid origin must be finite")
        if len(self.reference_radii) != 2 or any(math.isnan(v) or v == 0 for v in self.reference_radii):
            raise ValueError("POP needs two nonzero reference radii or infinity")
        ex = np.asarray(self.ex, dtype=complex)
        if ex.ndim != 2 or ex.size == 0 or not np.isfinite(ex).all():
            raise ValueError("Ex must be a finite nonempty two-dimensional complex field")
        object.__setattr__(self, "ex", ex)
        if self.ey is not None:
            ey = np.asarray(self.ey, dtype=complex)
            if ey.shape != ex.shape or not np.isfinite(ey).all():
                raise ValueError("Ey must be finite and match the Ex grid")
            object.__setattr__(self, "ey", ey)


def read_zbf(path, *, input_power: float) -> PopField:
    """读 OpticStudio v1 二进制或文本 ZBF 终面场，input_power 为发射功率（W）。返回 mm 网格和 √W/mm 复振幅。

    采样的复相位已相对于各轴的导引光束参考面。瑞利范围内取平面，范围外取束腰至本面的有符号距离。
    """
    return _read_zbf(path, input_power)[0]


def _read_zbf(path, input_power):
    if not math.isfinite(input_power) or input_power <= 0:
        raise ValueError("input power must be finite and positive")
    header = struct.Struct("<9i20d")
    with Path(path).open("rb") as stream:
        prefix = stream.read(3)
        stream.seek(0)
        ascii_file = prefix.startswith((b"A\n", b"A\r\n"))
        if ascii_file:
            stream.readline()
            tokens = (word for line in stream for word in line.split())
            try:
                values = tuple(int(next(tokens)) for _ in range(9)) + tuple(float(next(tokens)) for _ in range(20))
            except (RuntimeError, StopIteration, ValueError) as exc:
                raise ValueError("invalid text ZBF header") from exc
        else:
            raw = stream.read(header.size)
            if len(raw) != header.size:
                raise ValueError("incomplete binary ZBF header")
            values = header.unpack(raw)
        version, nx, ny, polarized, units = values[:5]
        if version != 1:
            raise NotImplementedError("only binary ZBF version 1 is supported")
        if not all(32 <= n <= 16384 and n & (n - 1) == 0 for n in (nx, ny)):
            raise ValueError("ZBF dimensions must be powers of two between 32 and 16384")
        if polarized not in (0, 1) or units not in range(4):
            raise ValueError("invalid ZBF polarization or length unit")
        scale = (1., 10., 25.4, 1000.)[units]
        dx, dy, zx, rayleigh_x, _, zy, rayleigh_y, _, wavelength, index = values[9:19]
        if not all(math.isfinite(v) and v > 0 for v in (dx, dy, rayleigh_x, rayleigh_y, wavelength, index)):
            raise ValueError("invalid ZBF grid, pilot Rayleigh length, wavelength or index")
        if not math.isfinite(zx) or not math.isfinite(zy):
            raise ValueError("invalid ZBF pilot beam position")
        count = nx * ny * (1 + polarized)
        if ascii_file:
            if os.fstat(stream.fileno()).st_size < 4*count:
                raise ValueError("text ZBF is too short for its dimensions")
            samples = np.fromiter((float(word) for word in tokens), dtype=np.float64, count=2*count).view(np.complex128)
            if next(tokens, None) is not None:
                raise ValueError("extended text ZBF payload")
        else:
            if os.fstat(stream.fileno()).st_size != header.size + count * 16:
                raise ValueError("ZBF file length disagrees with its grid and polarization")
            samples = np.fromfile(stream, dtype="<c16", count=count)
            if samples.size != count or stream.read(1):
                raise ValueError("incomplete or extended ZBF payload")
    dx, dy = dx * scale, dy * scale
    samples = samples.reshape(1 + polarized, ny, nx)
    samples /= math.sqrt(dx * dy)
    radii = tuple(z * scale if abs(z) > distance else math.inf
                  for z, distance in ((zx, rayleigh_x), (zy, rayleigh_y)))
    return PopField(samples[0], dx, dy, -(nx // 2) * dx, -(ny // 2) * dy, wavelength * scale,
                    input_power, samples[1] if polarized else None, radii), values, scale


def gaussian_receiver(field: PopField, waist_x, waist_y):
    """终面上居中的高斯腰模。腰半径为 1/e 振幅半径，返回与 POP 输入复场同相位参考的样点。"""
    if not all(math.isfinite(v) and v > 0 for v in (waist_x, waist_y)):
        raise ValueError("receiver waists must be finite and positive")
    ny, nx = field.ex.shape
    x = field.x_min + field.dx * np.arange(nx)
    y = (field.y_min + field.dy * np.arange(ny))[:, None]
    rx, ry = field.reference_radii
    envelope = (x / waist_x) ** 2 + (y / waist_y) ** 2
    phase = math.pi / field.wavelength_mm * (x ** 2 / rx + y ** 2 / ry)
    return np.exp(-envelope + 1j * phase)


@dataclass(frozen=True)
class PopFiberCoupling:
    """系统效率、接收效率、总耦合效率及 FICP 的两个复振幅。"""

    system_efficiency: float
    receiver_efficiency: float
    coupling: float
    ex: complex
    ey: complex

    def operand(self, data):
        """返回 FICP 的 Data 0–6。"""
        data = operator.index(data)
        if not 0 <= data <= 6:
            raise ValueError("FICP data must be in [0, 6]")
        return (self.coupling, abs(self.ex), self.ex.real, self.ex.imag, abs(self.ey), self.ey.real, self.ey.imag)[data]


def pop_fiber_overlap(field: PopField, receiver_x, receiver_y=None) -> PopFiberCoupling:
    """在终面等间距网格上计算复重叠。接收模式须与光场共用相位参考；省略 receiver_y 时两偏振使用同一模式。

    FICP 的复振幅按系统效率缩放，接收效率按两偏振的输出功率加权。
    """
    receiver_y = receiver_x if receiver_y is None else receiver_y
    powers, amplitudes = [], []
    for beam, receiver in ((field.ex, receiver_x), (field.ey, receiver_y)):
        if beam is None:
            powers.append(0.)
            amplitudes.append(0j)
            continue
        mode = np.asarray(receiver, dtype=complex)
        if mode.shape != beam.shape or not np.isfinite(mode).all():
            raise ValueError("receiver mode must be finite and match the POP field grid")
        norm = float(np.vdot(mode, mode).real)
        power = float(np.vdot(beam, beam).real)
        if not norm and power:
            raise ValueError("receiver mode has zero sampled power for a populated polarization")
        powers.append(power)
        amplitudes.append(complex(np.vdot(beam, mode)) / math.sqrt(power * norm) if power else 0j)
    total = sum(powers)
    system = min(1., total * field.dx * field.dy / field.input_power)
    efficiency = sum(p * abs(a) ** 2 for p, a in zip(powers, amplitudes)) / total if total else 0.
    return PopFiberCoupling(system, efficiency, system * efficiency, system * amplitudes[0], system * amplitudes[1])
