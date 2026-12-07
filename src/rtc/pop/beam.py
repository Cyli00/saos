import math
from dataclasses import dataclass

from ..analysis.pop_fiber import PopField


@dataclass(frozen=True)
class Pilot:
    position: float
    rayleigh: float
    waist: float

    def __post_init__(self):
        if not all(map(math.isfinite, (self.position, self.rayleigh, self.waist))) or min(self.rayleigh, self.waist) <= 0:
            raise ValueError("invalid pilot waist, position or Rayleigh range")

    @property
    def phase_radius(self):
        return self.position + self.rayleigh**2/self.position if self.position else math.inf

    @property
    def reference_radius(self):
        return self.position if abs(self.position) > self.rayleigh else math.inf

    @property
    def size(self):
        return self.waist * math.hypot(1., self.position / self.rayleigh)


@dataclass(frozen=True)
class BeamPlane:
    surface: int
    field: PopField
    pilot_x: Pilot
    pilot_y: Pilot
    index: float

    def __post_init__(self):
        if not math.isfinite(self.index) or self.index <= 0:
            raise ValueError("invalid refractive index")
