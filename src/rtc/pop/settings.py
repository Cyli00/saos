"""物理光学传播设置。所有长度为 mm，发散半角为度。"""

import math
import operator
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PopSettings:
    """sampling、width、waist 和 Jones 分量按 X、Y 排列。width=None 自动计算采样宽度。

    polarization 打开时，jones 省略则使用镜头的已指定偏振态。
    parameters 沿用各输入束的 OpticStudio 参数顺序，GaussianWaist 省略参数时取 waist。
    File 输入由 beam_file 指定，未给归一化量时沿用文件功率及偏振分量。
    peak_irradiance 按采样峰值归一化，input_power 按总功率归一化；两者均省略时峰值为 1。
    Multimode 通过 multimode_lines 接收 ZMM 指令。Laguerre 采用随软件发布的 Laguerre beam 模式。
    """

    start: int = 1
    end: int | None = None
    field: int = 1
    wave: int = 0
    sampling: tuple[int, int] = (32, 32)
    width: tuple[float, float] | None = (50., 50.)
    waist: tuple[float, float] = (5., 5.)
    receiver_waists: tuple[float, float] | None = None
    polarization: bool = False
    separate_xy: bool = False
    source: str = "GaussianWaist"
    parameters: tuple[float, ...] = ()
    input_power: float | None = None
    peak_irradiance: float | None = None
    jones: tuple[complex, complex] | None = None
    beam_file: str | Path | None = None
    multimode_lines: tuple[str, ...] = ()

    def __post_init__(self):
        if operator.index(self.start) < 0 or operator.index(self.field) < 1 or operator.index(self.wave) < 0:
            raise ValueError("invalid POP surface, field or wavelength number")
        if self.end is not None and operator.index(self.end) < self.start:
            raise ValueError("POP end surface precedes the start surface")
        if len(self.sampling) != 2 or any(not (32 <= operator.index(n) <= 16384 and n & (n-1) == 0)
                                           for n in self.sampling):
            raise ValueError("POP sampling must be two powers of two from 32 to 16384")
        for pair in (self.width, self.waist, self.receiver_waists):
            if pair is not None and (len(pair) != 2 or not all(math.isfinite(v) and v > 0 for v in pair)):
                raise ValueError("POP widths and waists must be two positive finite lengths")
        if not all(math.isfinite(v) for v in self.parameters):
            raise ValueError("POP source parameters must be finite")
        if self.peak_irradiance is not None and self.input_power is not None:
            raise ValueError("select either total power or peak irradiance")
        for value in (self.peak_irradiance, self.input_power):
            if value is not None and (not math.isfinite(value) or value <= 0):
                raise ValueError("POP power and peak irradiance must be positive and finite")
        if self.jones is not None and (len(self.jones) != 2 or not 0 < sum(abs(v)**2 for v in self.jones) < math.inf):
            raise ValueError("POP needs two finite Jones components of nonzero combined power")
