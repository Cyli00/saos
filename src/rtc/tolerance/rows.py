"""公差编辑器的原生行，保留未知操作数与文件尾部字段。"""

from dataclasses import dataclass, field, replace
import math
import re


@dataclass(frozen=True)
class Row:
    op: str
    int1: int = 0
    int2: int = 0
    minimum: float = 0.
    maximum: float = 0.
    int3: int = 0
    options: str = "0 0 0 0"
    comment: str = ""
    native: str = field(default="", compare=False, repr=False)

    def __post_init__(self):
        if not re.fullmatch("[A-Z0-9]{4}", self.op):
            raise ValueError("invalid tolerance operand name")
        if not all(isinstance(i, int) for i in (self.int1, self.int2, self.int3)):
            raise ValueError("tolerance operand parameters must be integers")
        if not all(math.isfinite(v) for v in (self.minimum, self.maximum)):
            raise ValueError("tolerance limits must be finite")
        if any(c in self.options + self.comment for c in "\r\n"):
            raise ValueError("invalid multiline tolerance record")

    @property
    def ignored(self):
        fields = self.options.split()
        return len(fields) >= 4 and fields[3] == "1"

    @property
    def inverse_fixed(self):
        return self.options.split()[:1] == ["1"]

    @classmethod
    def parse(cls, text):
        parts = text.strip().split(maxsplit=7)
        if not parts or parts[0] != "TOL" or len(parts) < 7:
            raise ValueError(f"invalid TOL record {text!r}")
        return cls(parts[1], int(parts[2]), int(parts[3]), float(parts[4]), float(parts[5]), int(parts[6]),
                   parts[7] if len(parts) > 7 else "", native=text.strip())

    def record(self):
        if self.native and Row.parse(self.native) == replace(self, comment=""):
            return self.native
        return (f"TOL {self.op} {self.int1:3d} {self.int2:3d} {self.minimum:.16E} {self.maximum:.16E} "
                f"{self.int3:3d} {self.options}").rstrip()
