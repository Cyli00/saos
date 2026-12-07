from __future__ import annotations

import math
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from saos import lensdata
from saos.lensdata import PAR_RE
from saos.protocol import ErrorCode, SaosError

NUMERIC_PARAMS = ("radius", "thickness", "conic", "semi_diameter", "mech_semi_diameter")
TEXT_PARAMS = ("material", "comment")
SURFACE_PARAMS = NUMERIC_PARAMS + TEXT_PARAMS
MATERIAL_MODES = ("model", "substitute")
DEFAULT_SUBSTITUTE_CATALOG = "SAOS_CDGM_INPROD"


def check_field(field: Any) -> int | tuple[float, float]:
    if isinstance(field, int) and not isinstance(field, bool):
        if field >= 1:
            return field
    elif isinstance(field, (tuple, list)) and len(field) == 2:
        try:
            x, y = float(field[0]), float(field[1])
        except (TypeError, ValueError):
            x = y = math.nan
        if math.isfinite(x) and math.isfinite(y):
            return x, y
    raise SaosError(ErrorCode.BAD_ARGS, f"field must be a field number (1, 2, ...) or (x, y) in the lens's field units, got {field!r}")


def merit_or_none(backend: Backend) -> float | None:
    try:
        return float(backend.merit_value())
    except SaosError as exc:
        if exc.code in (ErrorCode.BACKEND_UNSUPPORTED, ErrorCode.NO_LENS_LOADED):
            return None
        raise


def is_par(param: str) -> bool:
    return bool(PAR_RE.match(str(param)))


def check_param(param: str, allowed: tuple[str, ...] = SURFACE_PARAMS) -> None:
    if param not in allowed and not is_par(param):
        raise SaosError(ErrorCode.BAD_ARGS, f"unsupported surface parameter {param!r}; use one of {', '.join(allowed)} or par<N> (a Lens Data parameter column)")


def parse_numeric(param: str, value: Any) -> float:
    if isinstance(value, str) and value.strip().lower() in ("inf", "+inf", "infinity"):
        return math.inf
    if isinstance(value, str) and value.strip().lower() in ("-inf", "-infinity"):
        return -math.inf
    if isinstance(value, bool):
        raise SaosError(ErrorCode.BAD_ARGS, f"{param} needs a number, got {value!r}")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise SaosError(ErrorCode.BAD_ARGS, f"{param} needs a number, got {value!r}") from exc
    if math.isnan(number):
        raise SaosError(ErrorCode.BAD_ARGS, f"{param} cannot be NaN")
    return number


def check_size(param: str, number: float) -> None:
    if param in ("semi_diameter", "mech_semi_diameter") and not (math.isfinite(number) and number >= 0):
        raise SaosError(ErrorCode.BAD_ARGS, f"{param} must be a finite size >= 0, got {number}")


def same_path(a: str | Path, b: str | Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def needs_opticstudio(backend, what: str) -> SaosError:
    code = ErrorCode.BACKEND_UNSUPPORTED if backend.identity().get("backend") == "rtc" else ErrorCode.BAD_ARGS
    return SaosError(code, f"{what} needs OpticStudio; {type(backend).__name__} has none")


def same_number(a: float, b: float) -> bool:
    if math.isinf(a) or math.isinf(b):
        return a == b
    return abs(a - b) <= 1e-12 * max(1.0, abs(a), abs(b))


class Backend(ABC):

    @abstractmethod
    def start(self) -> dict[str, Any]:
        pass

    @abstractmethod
    def close(self) -> None: ...

    def identity(self) -> dict[str, Any]:
        return {"backend": None, "version": None, "precision": None}

    @abstractmethod
    def healthy(self) -> bool: ...

    @abstractmethod
    def load(self, path: Path) -> None: ...

    @abstractmethod
    def save_as(self, path: Path) -> None: ...

    @abstractmethod
    def new_system(self) -> None: ...

    @abstractmethod
    def system_info(self) -> dict[str, Any]: ...

    @abstractmethod
    def surfaces(self) -> list[dict[str, Any]]: ...

    def objects(self) -> list[dict[str, Any]]:
        return []

    @abstractmethod
    def set_surface(self, index: int, param: str, value: Any) -> dict[str, Any]:
        pass

    @abstractmethod
    def operand(self, name: str, int1: int, int2: int, data: list[float]) -> float: ...

    def native_file(self) -> Path | None:
        return None

    def needs_save(self) -> bool:
        return False

    def metric_support(self, *, operand: str | None = None, analysis: str | None = None) -> str:
        if analysis is not None and analysis not in self.analysis_types():
            return "unsupported"
        return "available" if self.identity().get("backend") == "zos" else "unknown"

    def analysis_types(self) -> list[str]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} has no analyses")

    def analysis(self, name: str, settings: dict[str, Any], text_path: Path) -> dict[str, Any]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} has no analyses")

    def surface_value(self, index: int, param: str) -> Any:
        return self.surfaces()[index].get(param)

    def surface_count(self) -> int:
        return len(self.surfaces())

    def surface_comments(self) -> dict[str, int]:
        found: dict[str, int] = {}
        for s in self.surfaces():
            found.setdefault(str(s.get("comment", "")), int(s["index"]))
        found.pop("", None)
        return found

    def get_param(self, key: str) -> Any:
        kind, ref, param = lensdata.parse_key(key)
        if kind != "surface":
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} cannot read {key}")
        value = self.surface_value(lensdata.surface(self, ref), "radius" if param == "curvature" else param)
        return (0.0 if value == 0 or math.isinf(value) else 1.0 / value) if param == "curvature" else value

    def set_param(self, key: str, value: Any) -> None:
        kind, ref, param = lensdata.parse_key(key)
        if kind != "surface":
            raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} cannot write {key}")
        if param == "curvature":
            param, value = "radius", math.inf if float(value) == 0 else 1.0 / float(value)
        self.set_surface(lensdata.surface(self, ref), param, value)


    def zosapi(self):
        raise needs_opticstudio(self, "zosapi")

    def surface_params(self, ref: int | str) -> list[dict[str, Any]]:
        raise needs_opticstudio(self, "surface_params")

    def object_index(self, ref: int | str) -> int:
        raise needs_opticstudio(self, "object")

    def nsc_objects(self) -> list[dict[str, Any]]:
        raise needs_opticstudio(self, "objects")

    def nsc_trace(self, **options: Any) -> dict[str, Any]:
        raise needs_opticstudio(self, "nsc_trace")

    def detector(self, ref: int | str, grid: bool = False) -> dict[str, Any]:
        raise needs_opticstudio(self, "detector")

    def ray_hits(self, zrd: str, refs: list[int | str], ray_filter: str = "", max_rays: int | None = None) -> dict[str, list]:
        raise needs_opticstudio(self, "ray_hits")

    def trace_batch(self, rays, to: int):
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no real ray tracer")

    def global_matrix(self, index: int):
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no surface transforms")

    def sag(self, index: int, x: float, y: float) -> float | None:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no surface geometry")

    def primary_wave(self) -> int:
        return next((i for i, w in enumerate(self.system_info()["wavelengths"], 1) if w["primary"]), 1)

    def wavelength_count(self) -> int:
        return len(self.system_info()["wavelengths"])

    def configuration_count(self) -> int:
        return 1

    def current_configuration(self) -> int:
        return 1

    def select_configuration(self, n: int) -> None:
        if isinstance(n, bool) or not isinstance(n, int) or n != 1:
            raise SaosError(ErrorCode.BAD_ARGS, "this backend has only configuration 1")

    def substitute_catalog(self, catalog: str | None) -> str:
        return (catalog or "").upper()

    def catalog_has(self, name: str, catalog: str) -> bool | None:
        return None

    def vary(self, surface: int, param: str, on: bool, mode: str | None = None, catalog: str | None = None) -> str:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support vary")

    def merit_append(self, rows: list[dict[str, Any]]) -> list[int]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no merit function")

    def merit_clear(self) -> None:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no merit function")

    def merit_jacobian(self, *, method: str = "hybrid") -> dict[str, Any]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} gives no merit Jacobian; rtc does (the stages before "
                        "delivery, or saos daemon use rtc)")

    def merit_value(self) -> float:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no merit function")

    def merit_rows(self) -> list[dict[str, Any]]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no merit function")

    def configurations(self) -> dict[str, Any]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no multi-configuration data")

    def catalogs_in_use(self) -> list[str]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no glass catalogs")

    def glass_status(self, name: str, catalogs: list[str]) -> str | None:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} has no glass catalogs")

    def insert_surface(self, index: int, surface_type: str = "Standard") -> str:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} cannot insert surfaces")

    def change_surface_type(self, index: int, surface_type: str) -> str:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} cannot change surface types")

    def set_solve(self, index: int, param: str, solve: dict[str, Any]) -> dict[str, Any]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(self).__name__} cannot set solves")

    def make_thermal(self, temperatures: list[float], tce: float) -> dict[str, Any]:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "this backend has no Make Thermal")

    def vary_config(self, rows: list[int], configs: list[int] | None, on: bool) -> dict[str, str]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} has no multiple configurations")

    def describe_model(self, folder: Path | None, prefix: str = "layout") -> dict[str, Any]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support describe_model")


    def build(self, prescription: dict[str, Any]) -> None:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support build")

    def snapshot(self) -> list[dict[str, Any]]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support snapshot")

    def seidel(self, wave: int = 0) -> dict[str, Any]:
        wave = int(wave) or int(self.primary_wave())
        names = {"W040": "SPHA", "W131": "COMA", "W222": "ASTI", "W220P": "FCUR", "W311": "DIST"}
        last = len(self.surfaces()) - 1
        surfaces = [{"surface": i, **{column: float(self.operand(op, i, wave, [])) for column, op in names.items()}}
                    for i in range(1, last)]
        return {"units": "waves", "wave": wave, "columns": list(names),
                "surfaces": surfaces,
                "totals": {column: float(sum(row[column] for row in surfaces)) for column in names}}

    def huygens(self, wave: int, pupil: int, image: int) -> Any:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support huygens")

    def wavefront_rms(self, wave: int, fields: list[int | tuple[float, float]]) -> list[float | None]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support wavefront_rms")

    def surface_aperture(self, index: int) -> dict[str, Any]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support surface_aperture")

    def viz_data(self, folder: Path | None, *, full: bool = True, rays: bool = True) -> dict[str, Any]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support viz_data")

    def interference(self) -> dict[str, Any]:
        raise SaosError(ErrorCode.ZOS_ERROR, f"{type(self).__name__} does not support interference")

