from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from saos.kit import KitMethods, parse_key, pupil
from saos.protocol import ErrorCode, SaosError


class FastLens(KitMethods):

    def __init__(self, backend):
        self.backend = backend
        self.cache: dict[Any, Any] = {}
        self.changed: dict[str, Any] = {}
        self.agreement: dict[str, Any] | None = None

    @property
    def held(self) -> dict[str, str]:
        return dict(self.backend.held)

    def set(self, changes=None, **kw):
        changes = {**(changes or {}), **kw}
        super().set(changes)
        self.changed.update(changes)
        self.cache.clear()

    def select(self, n: int) -> None:
        self.backend.select_configuration(n)
        self.cache.clear()

    def push(self, ctx, keys: Iterable[str] | None = None) -> dict[str, Any]:
        names = []
        for key in (list(self.changed) if keys is None else list(keys)):
            kind, ref, param = parse_key(key)
            key = f"{ref}.material" if kind == "surface" and param in ("nd", "vd", "dpgf") else key
            if key not in names:
                names.append(key)
        values = self.values(names)
        if values:
            ctx.set(values)
            note = getattr(ctx, "_note_rtc", None)
            if note is not None:
                note(True)
        return values

    def compare(self, ctx, fields: Iterable[Iterable[float]] = ((0.0, 0.0),), wave: int | Iterable[int] | None = None,
                grid: int = 7, to: int | str | None = None) -> dict[str, Any]:
        waves = ([ctx.backend.primary_wave()] if wave is None else [int(wave)] if isinstance(wave, (int, np.integer))
                 else [int(w) for w in wave])
        rows = [(w, float(hx), float(hy), px, py) for hx, hy in fields for w in waves for px, py in [(0.0, 0.0), *pupil(grid)]]
        return agreement(self.trace(rows, to), ctx.trace(rows, to))

    def op(self, name, int1=0, int2=0, *data):
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"the rtc copy has no operands ({name}); use ctx.op on OpticStudio")

    def analysis(self, name, settings=None):
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"the rtc copy has no analyses ({name}); use ctx.analysis on OpticStudio")

    def quick_focus(self):
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, "the rtc copy has no quick focus; use spot(..., refocus=True) or ctx.quick_focus")


def from_context(ctx, freeze_solves: bool = False) -> FastLens:
    from saos.backend.rtc import RtcBackend

    if getattr(ctx, "in_check", False):
        raise SaosError(ErrorCode.BAD_ARGS, "checks measure on the daemon's backend itself; the rtc copy is for exploration only")
    if ctx.backend.identity().get("backend") == "rtc":
        raise SaosError(ErrorCode.BAD_ARGS, "this instance computes on rtc already; use ctx itself (ctx.trace, ctx.op, ctx.set) instead of ctx.fast")
    export = getattr(ctx.backend, "export_rtc", None)
    if export is None:
        raise SaosError(ErrorCode.BACKEND_UNSUPPORTED, f"{type(ctx.backend).__name__} cannot hand its lens to rtc")
    folder = Path(tempfile.mkdtemp(prefix="saos-rtc-"))
    try:
        path = folder / "lens.zmx"
        model = export(path)
        glass_dir = model.get("glass_dir")
        backend = RtcBackend(path, model, glass_dir=Path(glass_dir) if glass_dir else None, freeze_solves=freeze_solves)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    fast = FastLens(backend)
    waves = list(range(1, backend.wavelength_count() + 1))
    diff = fast.compare(ctx, field_points(backend.lens), wave=waves, grid=5)
    fast.agreement = diff
    if not within_tolerance(diff):
        raise SaosError(ErrorCode.VERIFY_FAILED, f"rtc traces this lens differently from OpticStudio: {diff}", {"agreement": diff})
    return fast


POSITION_TOL = 1e-6
DIRECTION_TOL = 1e-7


def agreement(mine, ref) -> dict[str, Any]:
    both = mine.ok & ref.ok
    out: dict[str, Any] = {"rays": int(len(mine.ok)), "ok_rtc": int(mine.ok.sum()), "ok_opticstudio": int(ref.ok.sum()),
                           "ok_one_side": int((mine.ok != ref.ok).sum())}
    for k in ("x", "y", "z", "l", "m", "n"):
        diff = np.abs(getattr(mine, k)[both] - getattr(ref, k)[both])
        out[f"max_d{k}"] = float(diff.max()) if diff.size else None
    return out


def within_tolerance(diff: dict[str, Any]) -> bool:
    worst_pos = max(diff[k] or 0.0 for k in ("max_dx", "max_dy", "max_dz"))
    worst_dir = max(diff[k] or 0.0 for k in ("max_dl", "max_dm", "max_dn"))
    return not diff["ok_one_side"] and worst_pos <= POSITION_TOL and worst_dir <= DIRECTION_TOL


def field_points(lens) -> list[tuple[float, float]]:
    xs = [f[0] for f in lens.fields] or [0.0]
    ys = [f[1] for f in lens.fields] or [0.0]
    if lens.field_normalization == "rectangular":
        sx, sy = max(abs(v) for v in xs) or 1.0, max(abs(v) for v in ys) or 1.0
    else:
        sx = sy = max(float(np.hypot(x, y)) for x, y in zip(xs, ys)) or 1.0
    return [(x / sx, y / sy) for x, y in zip(xs, ys)]
