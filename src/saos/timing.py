from __future__ import annotations

import functools
import threading
import time
from typing import Any, Callable

_lock = threading.Lock()
_totals: dict[str, list[float]] = {}


def add(name: str, seconds: float) -> None:
    with _lock:
        entry = _totals.setdefault(name, [0, 0.0])
        entry[0] += 1
        entry[1] += seconds


def timed(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def inner(*args: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                add(name, time.perf_counter() - started)

        return inner

    return wrap


def snapshot() -> dict[str, tuple[int, float]]:
    with _lock:
        return {name: (int(calls), seconds) for name, (calls, seconds) in _totals.items()}


def delta(before: dict[str, tuple[int, float]], after: dict[str, tuple[int, float]]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for name, (calls, seconds) in after.items():
        base_calls, base_seconds = before.get(name, (0, 0.0))
        if calls != base_calls:
            out[name] = {"calls": calls - base_calls, "s": round(seconds - base_seconds, 4)}
    return out
