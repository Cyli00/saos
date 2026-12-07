from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Protocol

if TYPE_CHECKING:
    from . import zmx
    from .system import OpticalSystem

PROVIDERS: tuple[str, ...] = (".operands", ".lens_data", ".surface_data", ".analysis.fans", ".analysis.spot", ".analysis.fieldcurve", ".analysis.colour",
                             ".analysis.cardinal", ".analysis.distortion", ".analysis.sine_condition", ".analysis.biocular",
                             ".analysis.illumination", ".analysis.energy", ".analysis.diffraction_energy", ".analysis.power",
                             ".analysis.zernike", ".analysis.rms", ".analysis.diffraction", ".analysis.huygens",
                             ".analysis.transmission", ".coating_operands", ".analysis.gaussian", ".analysis.skew_gaussian", ".analysis.fiber", ".pop.operands", ".analysis.ray_operands", ".analysis.editor_rows", ".analysis.surface_rows", ".analysis.ghost_rows", ".analysis.huygens_rows", ".tolerance.desens")


class Source(Protocol):

    def lens_view(self) -> zmx.Lens:
        pass

    def system(self, wave: int) -> OpticalSystem:
        pass

    def thickness_span(self, first: int, last: int) -> float:
        pass


@dataclass(frozen=True)
class Request:
    source: Source
    int1: int
    int2: int
    data: tuple[float, float, float, float, float, float]

    @property
    def lens(self) -> zmx.Lens:
        return self.source.lens_view()

    def wave(self, number: int) -> int:
        lens = self.lens
        wave = int(number) or lens.primary_wave
        if not 1 <= wave <= len(lens.active_wavelengths):
            raise ValueError(f"wavelength {wave} out of range 1–{len(lens.active_wavelengths)}")
        return wave

    def system(self, number: int = 0) -> OpticalSystem:
        return self.source.system(self.wave(number))


@dataclass(frozen=True)
class Operand:
    name: str
    compute: Callable[[Request], float]
    reconciled: bool
    summary: str


class Registry:
    def __init__(self, providers: tuple[str, ...] = ()):
        self._providers = providers
        self._table: dict[str, Operand] = {}
        self._loaded = False

    def register(self, name: str, *, summary: str, reconciled: bool = False):
        key = name.upper()

        def wrap(compute: Callable[[Request], float]):
            if key in self._table:
                raise ValueError(f"operand {key} is registered twice")
            self._table[key] = Operand(key, compute, bool(reconciled), summary)
            return compute

        return wrap

    def table(self) -> dict[str, Operand]:
        if not self._loaded:
            self._loaded = True
            for module in self._providers:
                importlib.import_module(module, __package__)
        return dict(self._table)

    def evaluate(self, name: str, source: Source, int1: int, int2: int, data) -> float:
        operand = self.table().get(name.upper())
        if operand is None:
            raise KeyError(f"operand {name.upper()} is not registered")
        values = [float(v) for v in data][:6]
        padded = tuple(values + [0.0] * (6 - len(values)))
        return float(operand.compute(Request(source, int(int1), int(int2), padded)))


OPERANDS = Registry(PROVIDERS)
register = OPERANDS.register


def unreconciled_reason(name: str) -> str | None:
    if name in {"DLTN", "GRMN", "GRMX", "LPTD"}:
        return "rtc traces gradient-index media but does not evaluate index extrema or profile checks over the lens volume"
    if name in {"MSWA", "MSWN", "MSWS", "MSWT", "MSWX"}:
        return "square-wave harmonic synthesis disagrees with the native sampled MTF at nonzero frequencies"
    if name in ("CEHX", "CEHY"):
        return "Huygens centroid synthesis misses strict relative tolerance near zero; inspect the standalone analysis"
    if name in {"SCUR", "SCRV"}:
        return "directional curvature and cancellation near zero differ from the native sag stencil"
    if name in ("CVIG", "SVIG"):
        return "native field vignetting edits and their weights are not fully reconciled"
    return {
        "FOUC": "requires the saved reference shadowgram; native evaluation returned 9e9 without it",
        "CMFV": "requires a construction lens merit function; native total merit was 9e9 without it",
        "MECA": "averaging the two traced contrast shears misses native values by up to 5e-11 waves",
        "ERFP": "the native edge-response inversion window and fractional interpolation are unverified",
    }.get(name)
